import hashlib
import hmac
from fastapi import APIRouter, Request, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from ..database import get_db
from ..services import meta_service
from ..config import settings

router = APIRouter(prefix="/webhook", tags=["webhook"])


@router.get("/meta")
async def verify_webhook(
    hub_mode: str | None = None,
    hub_verify_token: str | None = None,
    hub_challenge: str | None = None,
):
    if hub_mode == "subscribe" and hub_verify_token == settings.META_VERIFY_TOKEN:
        return int(hub_challenge) if hub_challenge and hub_challenge.isdigit() else hub_challenge
    return {"error": "Token de verificação inválido"}


def _verify_meta_signature(raw_body: bytes, signature_header: str | None) -> bool:
    if not settings.META_APP_SECRET:
        # segredo nao configurado nesta instalacao: nao ha como validar, mantem
        # o comportamento anterior (aceita) para nao quebrar quem ainda nao
        # configurou a integracao Meta.
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(settings.META_APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    provided = signature_header.split("=", 1)[1]
    return hmac.compare_digest(expected, provided)


@router.post("/meta")
async def receive_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    raw_body = await request.body()
    if not _verify_meta_signature(raw_body, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(status_code=403, detail="Assinatura inválida")

    body = await request.json()
    entries = body.get("entry", [])
    for entry in entries:
        await meta_service.process_webhook_entry(entry, db)
    return {"status": "ok"}
