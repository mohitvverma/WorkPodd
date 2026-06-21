import sys
import asyncio
import threading
import shutil
import subprocess

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import os
import socket
import warnings

from pathlib import Path
from contextlib import asynccontextmanager

import uvicorn
import webbrowser
from loguru import logger
from fastapi import FastAPI

logger.remove()
logger.add(sys.stderr, diagnose=False, backtrace=True, level="INFO")

from fastapi import HTTPException

from workflows.core import db_connector
from workflows.core.db.client import initialize_pools
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

warnings.filterwarnings("ignore", category=ResourceWarning)
sys.path.insert(0, str(Path(__file__).parent))

from workflows.core.settings import config_settings
from workflows.graphs import create_graph
from workflows.routes import router as workflows_router
from workflows.auth.routes import router as auth_router
from workflows.auth.db import init_auth_db, close_auth_db
from workflows.core.db.rds_startup import ensure_rds_instance_available


def _is_docker() -> bool:
    return Path("/.dockerenv").exists()


def _build_react_app() -> None:
    """Build the React app and copy the output to ai_module/webapp-build/.
    Only runs when not inside Docker (Docker images are pre-built)."""
    if _is_docker():
        return

    root = Path(__file__).parent
    react_dir = root / "webapp-react"
    build_output = react_dir / "dist"
    target_dir = root / "ai_module" / "webapp-build"

    if not react_dir.exists():
        logger.warning(f"React source not found at {react_dir}, skipping build")
        return

    logger.info("Not running in Docker — building React app...")
    result = subprocess.run(
        ["npm", "run", "build"],
        cwd=str(react_dir),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        logger.error(f"React build failed:\n{result.stderr}")
        return

    if target_dir.exists():
        shutil.rmtree(target_dir)
    shutil.copytree(str(build_output), str(target_dir))
    logger.info(f"React build copied to {target_dir}")


def find_available_port(start_port: int, max_attempts: int = 100) -> int:
    for port in range(start_port, start_port + max_attempts):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("0.0.0.0", port))
                return port
        except OSError:
            continue
    raise RuntimeError(f"No available port found in range {start_port}-{start_port + max_attempts}")


def _seed_refund_db_sync() -> None:
    """Synchronous: create refund tables and seed demo data if empty. Called via run_in_executor."""
    from urllib.parse import quote as _quote
    from sqlalchemy import create_engine, text as _text
    from workflows.core.db.models import RefundBase

    host = os.environ.get("POSTGRES_HOST", "")
    pg_port = os.environ.get("POSTGRES_PORT", "5432")
    user = _quote(os.environ.get("POSTGRES_USER", ""), safe="")
    password = _quote(os.environ.get("POSTGRES_PASSWORD", ""), safe="")
    db = os.environ.get("POSTGRES_DATABASE", "test")
    sslmode = os.environ.get("POSTGRES_SSLMODE", "require")

    if not host or not user:
        logger.warning("POSTGRES_HOST or POSTGRES_USER not set — skipping refund DB seed")
        return

    try:
        engine = create_engine(
            f"postgresql+psycopg://{user}:{password}@{host}:{pg_port}/{db}",
            connect_args={"sslmode": sslmode},
        )
        RefundBase.metadata.create_all(engine)

        with engine.connect() as conn:
            count = conn.execute(_text("SELECT COUNT(*) FROM customers")).scalar()

        if count == 0:
            logger.info("Seeding refund demo data...")
            from workflows.core.db.seed_refund import seed
            seed(engine)
            logger.success("Refund demo data seeded")
        else:
            logger.info(f"Refund demo data already present ({count} customers)")

        engine.dispose()
    except Exception as e:
        logger.warning(f"Refund DB seed non-fatal error: {e}")


async def _seed_refund_db_if_empty() -> None:
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _seed_refund_db_sync)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting ShopAssist AI Application")

    # Ensure RDS instance is running before any DB connection
    logger.info("Checking RDS instance availability...")
    if not ensure_rds_instance_available():
        logger.error("RDS instance unavailable — aborting startup")
        raise RuntimeError("Cannot start: RDS instance is not available")

    # Create refund tables and seed demo data
    await _seed_refund_db_if_empty()

    if not db_connector or not db_connector.status:
        logger.error("Database connector not initialized or connection failed")
        raise RuntimeError("Cannot start application: Database connection is required but failed to initialize")

    logger.info(
        f"Database connector ready with {len(db_connector.table_names) if db_connector.table_names else 0} tables"
    )

    await initialize_pools()
    logger.info("Async pools (checkpointer, store) initialized in server event loop")

    checkpointer = db_connector.checkpointer
    checkpoint_pool = db_connector.checkpoint_pool
    store = db_connector.store

    if not checkpointer:
        logger.error("Checkpointer not initialized in db_connector")
        raise RuntimeError("Cannot start application: Checkpointer initialization failed")

    try:
        agent_graph = await create_graph(checkpointer, store=store)
        logger.info("Agent graph compiled as singleton")
    except Exception as graph_err:
        logger.error(f"Failed to compile agent graph: {graph_err}", exc_info=True)
        raise RuntimeError(f"Cannot start application: agent graph compilation failed — {graph_err}")

    app.state.agent_graph = agent_graph
    logger.info("Agent graph stored on app.state")

    try:
        await init_auth_db()
    except Exception as auth_err:
        logger.warning(f"Auth DB (MongoDB) unavailable — auth endpoints disabled: {auth_err}")

    yield

    if db_connector.store_ctx is not None:
        try:
            await db_connector.store_ctx.__aexit__(None, None, None)
            logger.info("Agent store singleton closed")
        except Exception as e:
            logger.warning(f"Error closing agent store: {e}")

    checkpointer_type = config_settings.CHECKPOINT_TYPE.lower()
    if checkpointer_type == "sqlite" and hasattr(checkpointer, '__aexit__'):
        try:
            await checkpointer.__aexit__(None, None, None)
            logger.info("SQLite checkpointer closed")
        except Exception as e:
            logger.warning(f"Error closing SQLite checkpointer: {e}")

    if checkpoint_pool:
        try:
            await checkpoint_pool.close()
            logger.info("Checkpoint pool closed")
        except Exception as e:
            logger.warning(f"Error closing checkpoint pool: {e}")

    await close_auth_db()
    logger.info("Shutting down Text-to-SQL Agent Application")


_build_react_app()

app = FastAPI(title="Text-to-SQL Agent", version="1.0.0", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(workflows_router)
app.include_router(workflows_router, prefix="/polaris/chat")

webapp_build_dir = Path(__file__).parent / "ai_module" / "webapp-build"
webapp_dir = Path(__file__).parent / "webapp"

if webapp_build_dir.exists():
    logger.info(f"Serving React app from {webapp_build_dir}")
    app.mount("/assets", StaticFiles(directory=str(webapp_build_dir / "assets")), name="assets")
    app.mount("/polaris/chat/assets", StaticFiles(directory=str(webapp_build_dir / "assets")), name="polaris_assets")

    @app.get("/")
    async def root():
        response = FileResponse(str(webapp_build_dir / "index.html"))
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        # Never intercept API or WebSocket paths
        if full_path.startswith(("workflows/", "auth/")):
            raise HTTPException(status_code=404)
        file_path = webapp_build_dir / full_path
        if file_path.exists() and file_path.is_file():
            return FileResponse(str(file_path))
        # For paths with a file extension that weren't found, return 404
        if "." in Path(full_path).name:
            raise HTTPException(status_code=404, detail=f"Static file not found: {full_path}")
        # SPA fallback for client-side routes
        response = FileResponse(str(webapp_build_dir / "index.html"))
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return response

elif webapp_dir.exists():
    logger.info(f"Serving old webapp from {webapp_dir}")
    app.mount("/ui", StaticFiles(directory=str(webapp_dir)), name="ui")

    @app.get("/login")
    async def login():
        response = FileResponse(str(webapp_dir / "login.html"))
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response

    @app.get("/")
    async def root():
        response = FileResponse(str(webapp_dir / "index.html"))
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response
else:
    logger.warning(f"No webapp found. Tried {webapp_build_dir} and {webapp_dir}")


if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    preferred_port = int(os.getenv("PORT", 8000))

    port = find_available_port(preferred_port)
    if port != preferred_port:
        logger.warning(f"Port {preferred_port} is in use, using port {port} instead")

    logger.info(f"Starting server on {host}:{port}")
    logger.info(f"Open http://localhost:{port} in your browser")

    timer = threading.Timer(2.0, lambda: webbrowser.open(f"http://localhost:{port}"))
    timer.start()

    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="info",
        ws="websockets",
        ws_ping_interval=config_settings.WS_PING_INTERVAL,
        ws_ping_timeout=config_settings.WS_PING_TIMEOUT,
        backlog=2048,
        timeout_keep_alive=75,
    )
