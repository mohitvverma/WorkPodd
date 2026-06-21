"""
Refund agent tool implementations.

7 tools replace the previous 11 analytics tools.
Each tool is an async function registered with @tool.
Tools query the refund DB tables: customers, orders, refund_requests, refund_policy.
"""

import json
import asyncio
from datetime import datetime, date, timezone
from decimal import Decimal
from typing import Optional
from urllib.parse import quote as url_quote
import os

from loguru import logger
from langchain_core.tools import BaseTool, tool, ToolException
from langchain_core.runnables import RunnableConfig
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy import text


# ── Async DB engine (lazy-initialised once) ───────────────────────────────────

_refund_engine = None
_refund_session_factory: Optional[async_sessionmaker] = None


def _build_async_url() -> str:
    host = os.environ["POSTGRES_HOST"]
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = url_quote(os.environ["POSTGRES_USER"], safe="")
    password = url_quote(os.environ["POSTGRES_PASSWORD"], safe="")
    db = os.environ.get("POSTGRES_DATABASE", "test")
    sslmode = os.environ.get("POSTGRES_SSLMODE", "require")
    return f"postgresql+psycopg://{user}:{password}@{host}:{port}/{db}?sslmode={sslmode}"


async def _get_session() -> async_sessionmaker:
    global _refund_engine, _refund_session_factory
    if _refund_session_factory is None:
        _refund_engine = create_async_engine(
            _build_async_url(),
            pool_size=5,
            max_overflow=10,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
        _refund_session_factory = async_sessionmaker(
            _refund_engine, expire_on_commit=False, class_=AsyncSession
        )
    return _refund_session_factory


# ── Serialisation helpers ─────────────────────────────────────────────────────

def _json_default(obj):
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Not JSON serialisable: {type(obj)}")


def _ok(data: dict) -> str:
    return json.dumps({"success": True, **data}, default=_json_default)


def _fail(message: str) -> None:
    raise ToolException(json.dumps({"success": False, "error": message}))


# ── DB query helpers ──────────────────────────────────────────────────────────

async def _query_one(sql: str, params: dict) -> Optional[dict]:
    factory = await _get_session()
    async with factory() as session:
        result = await session.execute(text(sql), params)
        row = result.mappings().first()
        return dict(row) if row else None


async def _query_many(sql: str, params: dict) -> list[dict]:
    factory = await _get_session()
    async with factory() as session:
        result = await session.execute(text(sql), params)
        return [dict(r) for r in result.mappings()]


async def _execute(sql: str, params: dict) -> int:
    """Execute INSERT/UPDATE, return lastval (id) or 0."""
    factory = await _get_session()
    async with factory() as session:
        result = await session.execute(text(sql), params)
        await session.commit()
        row = result.first()
        return row[0] if row else 0


# ── Tool implementations ──────────────────────────────────────────────────────

async def lookup_customer(
    identifier: str,
    config: RunnableConfig = None,
) -> str:
    """Look up a customer profile by email address or numeric customer ID.

    Call this first whenever a refund request is received.
    Returns account tier (standard/premium/vip), flag status, total orders, and total refunds issued.

    Args:
        identifier: Customer email address (e.g. alice.johnson@shopmail.com) or numeric ID (e.g. 1).
    """
    try:
        ident = identifier.strip()
        if ident.isdigit():
            row = await _query_one(
                "SELECT * FROM customers WHERE id = :id",
                {"id": int(ident)},
            )
        else:
            row = await _query_one(
                "SELECT * FROM customers WHERE lower(email) = lower(:email)",
                {"email": ident},
            )
        if not row:
            _fail(f"No customer found for '{identifier}'. Verify the email address or ID.")
        return _ok({"customer": row})
    except ToolException:
        raise
    except Exception as e:
        logger.error(f"lookup_customer error: {e}", exc_info=True)
        _fail(f"Unexpected error: {str(e)}")


async def lookup_order(
    identifier: str,
    config: RunnableConfig = None,
) -> str:
    """Look up an order by order number or numeric order ID.

    Returns product name, category, amount, delivery date, order status, and digital flag.
    Always call this before evaluating refund eligibility.

    Args:
        identifier: Order number (e.g. ORD-2026-10001) or numeric order ID (e.g. 1).
    """
    try:
        ident = identifier.strip()
        if ident.isdigit():
            row = await _query_one(
                "SELECT * FROM orders WHERE id = :id",
                {"id": int(ident)},
            )
        else:
            row = await _query_one(
                "SELECT * FROM orders WHERE upper(order_number) = upper(:num)",
                {"num": ident},
            )
        if not row:
            _fail(f"No order found for '{identifier}'. Verify the order number.")
        return _ok({"order": row})
    except ToolException:
        raise
    except Exception as e:
        logger.error(f"lookup_order error: {e}", exc_info=True)
        _fail(f"Unexpected error: {str(e)}")


async def get_customer_orders(
    customer_id: int,
    config: RunnableConfig = None,
) -> str:
    """Retrieve all recent orders for a customer by their numeric customer ID.

    Use this when the customer has not specified a particular order and you need
    to show them their order history or identify the relevant order.

    Args:
        customer_id: Numeric customer ID from the customers table.
    """
    try:
        rows = await _query_many(
            """
            SELECT * FROM orders
            WHERE customer_id = :cid
            ORDER BY ordered_at DESC
            LIMIT 20
            """,
            {"cid": customer_id},
        )
        return _ok({"orders": rows, "count": len(rows)})
    except ToolException:
        raise
    except Exception as e:
        logger.error(f"get_customer_orders error: {e}", exc_info=True)
        _fail(f"Unexpected error: {str(e)}")


async def check_refund_history(
    order_id: int,
    config: RunnableConfig = None,
) -> str:
    """Check whether a refund request has already been made for this order.

    Always call this before approving or denying. A second refund on the same
    order is ineligible per the already_returned policy rule.

    Args:
        order_id: Numeric order ID from the orders table.
    """
    try:
        rows = await _query_many(
            """
            SELECT rr.id, rr.decision, rr.denial_reason, rr.amount_approved,
                   rr.requested_at, rr.decided_at, rr.reason
            FROM refund_requests rr
            WHERE rr.order_id = :oid
            ORDER BY rr.requested_at DESC
            """,
            {"oid": order_id},
        )
        return _ok({"history": rows, "prior_requests": len(rows)})
    except ToolException:
        raise
    except Exception as e:
        logger.error(f"check_refund_history error: {e}", exc_info=True)
        _fail(f"Unexpected error: {str(e)}")


async def get_refund_policy(
    config: RunnableConfig = None,
) -> str:
    """Retrieve the complete refund policy document.

    Returns all policy rules as key-value pairs. Call this to verify the exact
    return window, digital product rules, flagged account rules, and other conditions
    before making a decision.
    """
    try:
        rows = await _query_many(
            "SELECT rule_key, rule_text FROM refund_policy ORDER BY id",
            {},
        )
        return _ok({"policy_rules": rows, "total_rules": len(rows)})
    except ToolException:
        raise
    except Exception as e:
        logger.error(f"get_refund_policy error: {e}", exc_info=True)
        _fail(f"Unexpected error: {str(e)}")


async def approve_refund(
    customer_id: int,
    order_id: int,
    refund_reason: str,
    agent_reasoning: str,
    amount: Optional[float] = None,
    config: RunnableConfig = None,
) -> str:
    """Record an approved refund decision in the database.

    Only call this after ALL of these steps are complete:
    1. Confirmed customer via lookup_customer
    2. Confirmed order via lookup_order
    3. Verified no prior refund via check_refund_history
    4. Loaded and applied policy via get_refund_policy
    5. Confirmed eligibility under the applicable policy rule

    Args:
        customer_id: Numeric customer ID.
        order_id: Numeric order ID.
        refund_reason: The customer's stated reason for the refund request.
        agent_reasoning: Your complete reasoning — which policy rule was applied and why this qualifies.
        amount: Refund amount in USD. If None, the full order amount is refunded.
    """
    try:
        order = await _query_one("SELECT * FROM orders WHERE id = :id", {"id": order_id})
        if not order:
            _fail(f"Order ID {order_id} not found.")

        approved_amount = Decimal(str(amount)) if amount is not None else order["amount"]
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        request_id = await _execute(
            """
            INSERT INTO refund_requests
                (customer_id, order_id, reason, decision, denial_reason,
                 agent_reasoning, amount_requested, amount_approved,
                 requested_at, decided_at)
            VALUES
                (:cid, :oid, :reason, 'approved', NULL,
                 :reasoning, :amount_req, :amount_appr,
                 :now, :now)
            RETURNING id
            """,
            {
                "cid": customer_id,
                "oid": order_id,
                "reason": refund_reason,
                "reasoning": agent_reasoning,
                "amount_req": order["amount"],
                "amount_appr": approved_amount,
                "now": now,
            },
        )

        logger.info(f"Refund APPROVED: request_id={request_id} order={order_id} amount={approved_amount}")
        return _ok({
            "decision": "approved",
            "refund_request_id": request_id,
            "amount_approved": float(approved_amount),
            "message": (
                f"Refund of ${float(approved_amount):.2f} approved for order {order['order_number']}. "
                "Funds will be returned to the original payment method within 5-7 business days."
            ),
        })
    except ToolException:
        raise
    except Exception as e:
        logger.error(f"approve_refund error: {e}", exc_info=True)
        _fail(f"Unexpected error saving approval: {str(e)}")


async def deny_refund(
    customer_id: int,
    order_id: int,
    refund_reason: str,
    denial_reason: str,
    agent_reasoning: str,
    config: RunnableConfig = None,
) -> str:
    """Record a denied refund decision in the database.

    Only call this after you have verified through policy rules that the request
    does not qualify. The denial_reason will be shown to the customer — make it
    clear, specific, and cite the policy rule by name.

    Args:
        customer_id: Numeric customer ID.
        order_id: Numeric order ID.
        refund_reason: The customer's stated reason for the refund request.
        denial_reason: Customer-facing explanation (cite policy rule name, e.g. 'per the digital_products policy').
        agent_reasoning: Your full internal reasoning trace — every rule checked and why it fails.
    """
    try:
        order = await _query_one("SELECT * FROM orders WHERE id = :id", {"id": order_id})
        if not order:
            _fail(f"Order ID {order_id} not found.")

        now = datetime.now(timezone.utc).replace(tzinfo=None)

        request_id = await _execute(
            """
            INSERT INTO refund_requests
                (customer_id, order_id, reason, decision, denial_reason,
                 agent_reasoning, amount_requested, amount_approved,
                 requested_at, decided_at)
            VALUES
                (:cid, :oid, :reason, 'denied', :denial,
                 :reasoning, :amount_req, 0,
                 :now, :now)
            RETURNING id
            """,
            {
                "cid": customer_id,
                "oid": order_id,
                "reason": refund_reason,
                "denial": denial_reason,
                "reasoning": agent_reasoning,
                "amount_req": order["amount"],
                "now": now,
            },
        )

        logger.info(f"Refund DENIED: request_id={request_id} order={order_id} reason={denial_reason[:80]}")
        return _ok({
            "decision": "denied",
            "refund_request_id": request_id,
            "denial_reason": denial_reason,
        })
    except ToolException:
        raise
    except Exception as e:
        logger.error(f"deny_refund error: {e}", exc_info=True)
        _fail(f"Unexpected error saving denial: {str(e)}")


# ── Register tools ────────────────────────────────────────────────────────────

tool_lookup_customer: BaseTool = tool(lookup_customer, parse_docstring=True)
tool_lookup_customer.name = "lookup_customer"
tool_lookup_customer.handle_tool_error = True

tool_lookup_order: BaseTool = tool(lookup_order, parse_docstring=True)
tool_lookup_order.name = "lookup_order"
tool_lookup_order.handle_tool_error = True

tool_get_customer_orders: BaseTool = tool(get_customer_orders, parse_docstring=True)
tool_get_customer_orders.name = "get_customer_orders"
tool_get_customer_orders.handle_tool_error = True

tool_check_refund_history: BaseTool = tool(check_refund_history, parse_docstring=True)
tool_check_refund_history.name = "check_refund_history"
tool_check_refund_history.handle_tool_error = True

tool_get_refund_policy: BaseTool = tool(get_refund_policy, parse_docstring=False)
tool_get_refund_policy.name = "get_refund_policy"
tool_get_refund_policy.handle_tool_error = True

tool_approve_refund: BaseTool = tool(approve_refund, parse_docstring=True)
tool_approve_refund.name = "approve_refund"
tool_approve_refund.handle_tool_error = True

tool_deny_refund: BaseTool = tool(deny_refund, parse_docstring=True)
tool_deny_refund.name = "deny_refund"
tool_deny_refund.handle_tool_error = True

ALL_TOOLS = [
    tool_lookup_customer,
    tool_lookup_order,
    tool_get_customer_orders,
    tool_check_refund_history,
    tool_get_refund_policy,
    tool_approve_refund,
    tool_deny_refund,
]
