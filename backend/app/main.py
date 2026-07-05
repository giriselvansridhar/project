"""
FastAPI application entrypoint.

Run with:  uvicorn app.main:app --reload --port 8000   (from backend/)
"""
import asyncio
import contextlib

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from .database import SessionLocal, init_db
from .rate_limit import RateLimitMiddleware
from .routers import auth, organizations, projects, queues, jobs, workers, dashboard
from .websocket_manager import manager


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    broadcaster_task = asyncio.create_task(_broadcast_loop())
    yield
    broadcaster_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await broadcaster_task


app = FastAPI(
    title="Distributed Job Scheduler API",
    description="REST API for the intern assignment: a production-inspired distributed job scheduling platform.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RateLimitMiddleware)

app.include_router(auth.router)
app.include_router(organizations.router)
app.include_router(projects.router)
app.include_router(queues.router)
app.include_router(jobs.router)
app.include_router(workers.router)
app.include_router(dashboard.router)


@app.get("/")
def root():
    return {"service": "Distributed Job Scheduler API", "docs": "/docs", "websocket": "/ws/live"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.websocket("/ws/live")
async def websocket_live(websocket: WebSocket):
    """Bonus feature: dashboard clients connect here for push updates.
    We don't need anything *from* the client, so we just accept and wait --
    the broadcast loop below pushes snapshots to every connected socket."""
    await manager.connect(websocket)
    try:
        while True:
            # We don't expect client messages, but reading keeps the socket
            # alive and lets us detect disconnects promptly.
            await websocket.receive_text()
    except WebSocketDisconnect:
        await manager.disconnect(websocket)


async def _broadcast_loop():
    """Every 2s, push a fresh dashboard snapshot to all connected clients.
    Polling the DB from a single background task (rather than each worker
    pushing events over some pub/sub) keeps the demo dependency-free while
    still giving the dashboard a live feel."""
    from .routers.dashboard import build_summary

    while True:
        await asyncio.sleep(2)
        if not manager.active:
            continue
        db = SessionLocal()
        try:
            summary = build_summary(db)
            await manager.broadcast("dashboard_snapshot", summary)
        except Exception as e:  # pragma: no cover - defensive, keep loop alive
            await manager.broadcast("error", {"message": str(e)})
        finally:
            db.close()
