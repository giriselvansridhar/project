"""
Bonus feature: WebSocket live-update hub.

Any state change (job created/claimed/completed/failed, worker heartbeat,
queue paused/resumed) is broadcast as a small JSON event to every connected
dashboard client. The dashboard falls back to polling automatically if the
socket drops, so this is an enhancement, not a hard dependency.
"""
import asyncio
import json
from typing import Any

from fastapi import WebSocket


class ConnectionManager:
    def __init__(self):
        self.active: list[WebSocket] = []
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        async with self._lock:
            self.active.append(websocket)

    async def disconnect(self, websocket: WebSocket):
        async with self._lock:
            if websocket in self.active:
                self.active.remove(websocket)

    async def broadcast(self, event_type: str, data: dict[str, Any]):
        message = json.dumps({"type": event_type, "data": data})
        stale = []
        for ws in list(self.active):
            try:
                await ws.send_text(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            await self.disconnect(ws)


manager = ConnectionManager()
