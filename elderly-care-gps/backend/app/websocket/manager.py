import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Set

from fastapi import WebSocket


class ConnectionManager:
    """
    In-memory WebSocket connection manager for Phase 1 (single Backend process).
    Limitation: Cannot fan out across multiple backend workers/instances.
    Phase 2 upgrade path: Replace local subscriber sets with Redis Pub/Sub.
    """

    def __init__(self) -> None:
        self._connections: Dict[str, Set[WebSocket]] = {}

    async def connect(self, device_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.setdefault(device_id, set()).add(websocket)

    def disconnect(self, device_id: str, websocket: WebSocket) -> None:
        subs = self._connections.get(device_id)
        if not subs:
            return
        subs.discard(websocket)
        if not subs:
            self._connections.pop(device_id, None)

    def active_count(self, device_id: str) -> int:
        return len(self._connections.get(device_id, set()))

    async def broadcast_event(
        self,
        device_id: str,
        event_type: str,
        payload: Dict[str, Any],
        event_id: str | None = None,
        elderly_id: str | None = None,
        user_id: str | None = None,
    ) -> None:
        subs = list(self._connections.get(device_id, set()))
        if not subs:
            return

        envelope = {
            "event_id": event_id or str(uuid.uuid4()),
            "event_type": event_type,
            "schema_version": 1,
            "device_id": device_id,
            "elderly_id": elderly_id,
            "user_id": user_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        }

        stale: list[WebSocket] = []
        for ws in subs:
            try:
                await ws.send_json(envelope)
            except Exception:
                stale.append(ws)

        for ws in stale:
            self.disconnect(device_id, ws)


ws_manager = ConnectionManager()
