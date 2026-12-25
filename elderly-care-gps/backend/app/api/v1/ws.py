from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from sqlalchemy.orm import Session

from app.core.security import consume_ws_ticket
from app.database.session import SessionLocal
from app.models import Device, User
from app.services.auth_service import AuthContext, check_device_permission
from app.websocket.manager import ws_manager

router = APIRouter(tags=["WebSocket"])


@router.websocket("/ws/v1/gps/{device_id}")
async def gps_device_websocket(websocket: WebSocket, device_id: str):
    """
    Real-time GPS WebSocket endpoint.
    Authentication: Requires a short-lived single-use ticket (?ticket=...) obtained from
    POST /api/v1/auth/ws-ticket. Never accepts long-lived JWTs in the URL query string.
    """
    ticket = websocket.query_params.get("ticket")
    if not ticket:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Missing WS ticket")
        return

    user_id = consume_ws_ticket(ticket, device_id)
    if not user_id:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid or expired WS ticket")
        return

    db: Session = SessionLocal()
    try:
        user = db.get(User, user_id)
        device = db.get(Device, device_id)
        if not user or not user.is_active or not device:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
            return
        try:
            check_device_permission(
                db,
                AuthContext(user=user, token_type="user"),
                device_id,
                "view",
            )
        except Exception:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Forbidden")
            return
    finally:
        db.close()

    await ws_manager.connect(device_id, websocket)
    try:
        while True:
            # Keep-alive / ping handling from client
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        ws_manager.disconnect(device_id, websocket)
    except Exception:
        ws_manager.disconnect(device_id, websocket)
