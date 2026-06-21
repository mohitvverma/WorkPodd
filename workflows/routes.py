import asyncio
import json
import time
from collections import deque
from datetime import datetime

from loguru import logger
from fastapi import APIRouter, WebSocketDisconnect, WebSocket

from workflows.core import MESSAGE_TYPE_ERROR, MESSAGE_TYPE_END
from workflows.utils import parse_input
from workflows.models import AgentRequestModel
from workflows.core.settings import config_settings
from workflows.service import message_generator


router = APIRouter(prefix="/workflows", tags=["workflows", "agents"])


@router.websocket("/stream")
async def agent_websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    logger.info(f"Step 1: {datetime.now()} socket accepted")

    reader_task = None
    heartbeat_task = None
    message_queue = None

    try:
        agent_graph = websocket.app.state.agent_graph

        if not agent_graph:
            logger.error("Agent graph is not available on app.state.")
            await websocket.send_json({"type": MESSAGE_TYPE_ERROR, "content_type": None, "message": "Agent not initialized."})
            await websocket.close()
            return

        first_message_json = None
        while first_message_json is None:
            first_message_text = await websocket.receive_text()
            try:
                candidate = json.loads(first_message_text)
            except json.JSONDecodeError:
                logger.error(f"First message is not valid JSON (length={len(first_message_text)})")
                await websocket.send_json({"type": MESSAGE_TYPE_ERROR, "content_type": None, "message": "Invalid message format."})
                await websocket.close()
                return
            if isinstance(candidate, dict) and candidate.get("type") in ("pong", "cancel"):
                continue
            first_message_json = candidate

        first_message_data = AgentRequestModel(**first_message_json)

        if first_message_data.graph_initialization:
            await websocket.send_text(json.dumps({
                "type": "ping",
                "message": "Graph initialized successfully"
            }))
            actual_message_text = await websocket.receive_text()
            try:
                first_message_json = json.loads(actual_message_text)
            except json.JSONDecodeError:
                logger.error(f"Message after graph init is not valid JSON")
                await websocket.send_json({"type": MESSAGE_TYPE_ERROR, "content_type": None, "message": "Invalid message format."})
                await websocket.close()
                return
            user_input = AgentRequestModel(**first_message_json)
        else:
            user_input = first_message_data

        cancel_event: asyncio.Event = asyncio.Event()
        message_queue: asyncio.Queue = asyncio.Queue()
        reader_closed = asyncio.Event()

        async def single_reader(ws: WebSocket):
            try:
                while True:
                    raw = await ws.receive_text()
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        logger.warning(f"[INPUT] Invalid JSON received (length={len(raw)})")
                        continue

                    if isinstance(msg, dict) and msg.get("type") == "cancel":
                        cancel_event.set()
                        logger.info("[CANCEL] Cancel signal received")
                    elif isinstance(msg, dict) and msg.get("type") == "pong":
                        continue
                    else:
                        await message_queue.put(msg)
            except (WebSocketDisconnect, RuntimeError):
                pass
            finally:
                reader_closed.set()
                cancel_event.set()

        async def heartbeat(ws: WebSocket):
            try:
                while not reader_closed.is_set():
                    await asyncio.sleep(config_settings.HEARTBEAT_INTERVAL_SECONDS)
                    await ws.send_json({"type": "ping"})
            except Exception:
                pass

        reader_task = asyncio.create_task(single_reader(websocket))
        heartbeat_task = asyncio.create_task(heartbeat(websocket))

        message_timestamps: deque = deque(maxlen=config_settings.RATE_LIMIT_MAX_MESSAGES)
        first_iteration = True
        last_message_time = time.time()

        while True:
            start_time = time.time()
            cancel_event.clear()

            if first_iteration:
                first_iteration = False
            else:
                logger.debug(f"Step 2: {datetime.now()} waiting for next user input")
                try:
                    parsed = await asyncio.wait_for(message_queue.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    if reader_closed.is_set():
                        break
                    if time.time() - last_message_time > config_settings.WS_IDLE_TIMEOUT_SECONDS:
                        logger.info(f"[IDLE] Connection idle for {config_settings.WS_IDLE_TIMEOUT_SECONDS}s — closing")
                        break
                    continue
                last_message_time = time.time()
                user_input = AgentRequestModel(**parsed)

            now = time.time()
            message_timestamps.append(now)
            if len(message_timestamps) >= config_settings.RATE_LIMIT_MAX_MESSAGES and (now - message_timestamps[0]) < config_settings.RATE_LIMIT_WINDOW_SECONDS:
                logger.warning(f"[RATE_LIMIT] Connection rate limited: {config_settings.RATE_LIMIT_MAX_MESSAGES} messages in {now - message_timestamps[0]:.1f}s")
                await websocket.send_json({
                    "type": MESSAGE_TYPE_ERROR,
                    "content_type": None,
                    "message": "Too many messages. Please wait a moment before sending more."
                })
                continue

            logger.info(f"Step 3: {datetime.now()} processing request")

            if user_input.graph_initialization:
                logger.info("Graph initialization request received, graph already initialized, sending ping.")
                await websocket.send_text(json.dumps({
                    "type": "ping",
                    "message": "Graph initialized successfully"
                }))
                continue

            kwargs, run_id = await parse_input(None, user_input, websocket)
            kwargs['config']['configurable']['websocket'] = websocket

            question = getattr(user_input, "question", "")
            if question and question.strip():
                await websocket.send_json({
                    "type": "stream",
                    "content_type": "processing",
                    "message": {
                        "status": "started",
                        "run_id": str(run_id),
                        "question": question[:config_settings.QUESTION_PREVIEW_LENGTH]
                    }
                })

            try:
                await message_generator(
                    user_input,
                    websocket,
                    run_id,
                    kwargs,
                    agent_graph,
                    cancel_event=cancel_event,
                    message_queue=message_queue,
                )
            except Exception as msg_gen_error:
                logger.error(f"Error in message_generator: {msg_gen_error}", exc_info=True)
                try:
                    await websocket.send_json({
                        "type": MESSAGE_TYPE_ERROR,
                        "content_type": None,
                        "message": "An error occurred while processing your request. Please try again."
                    })
                except RuntimeError as ws_err:
                    logger.warning(f"Could not send error message (WebSocket may be closed): {ws_err}")

            end_time = time.time()
            logger.info(f"Request execution time: {end_time - start_time:.2f} seconds")

            try:
                await websocket.send_text(json.dumps({
                    "type": MESSAGE_TYPE_END,
                    "content_type": None,
                    "message": ""
                }))
            except RuntimeError as ws_err:
                logger.warning(f"Could not send end message (WebSocket may be closed): {ws_err}")

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")

    except RuntimeError as e:
        if "not connected" in str(e).lower() or "closed" in str(e).lower():
            logger.info(f"WebSocket connection closed: {e}")
        else:
            logger.exception(f"RuntimeError in WebSocket processing loop: {e}")

    except Exception as e:
        logger.exception(f"Error in WebSocket processing loop: {e}")
        try:
            await websocket.send_json({
                "type": MESSAGE_TYPE_ERROR,
                "content_type": None,
                "message": "An error occurred while processing your request. Please try again."
            })
        except Exception:
            pass

    finally:
        if reader_task:
            reader_task.cancel()
            try:
                await reader_task
            except (asyncio.CancelledError, Exception):
                pass
        if heartbeat_task:
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except (asyncio.CancelledError, Exception):
                pass

        if message_queue:
            while not message_queue.empty():
                try:
                    message_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break

        logger.info("Exiting WebSocket processing loop — all resources released.")
