"""Entrada privada da Evolution. Execute como serviço separado da API de atendimento."""
import hmac
import json
import logging
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response

logger = logging.getLogger("atendeai.evolution_signer")
# Destino do webhook da API de atendimento. O padrão é o endereço interno
# do Compose (serviço atendeai-api). Quando a API não está na mesma rede
# (ex.: API no Render e assinador em outro host), defina
# ATENDEAI_WEBHOOK_URL com a URL pública do webhook.
WEBHOOK = os.getenv(
    "ATENDEAI_WEBHOOK_URL", "http://atendeai-api:8000/webhooks/whatsapp"
)
MAX_BODY = 1024 * 1024  # Eventos sem mídia em base64.


def authenticate(request: Request) -> tuple[str, str]:
    token = os.getenv("EVOLUTION_WEBHOOK_TOKEN", "")
    secret = os.getenv("ATENDEAI_WEBHOOK_SECRET", "")
    instance = os.getenv("EVOLUTION_INSTANCE", "")
    if (not token.isascii() or not token.isprintable() or not token or " " in token
            or not secret.strip() or not instance.strip() or token == secret):
        logger.error("Assinador indisponível por configuração inválida")
        raise HTTPException(503, "Assinador indisponível")

    values = request.headers.getlist("authorization")
    if len(values) != 1 or not values[0].isascii():
        raise HTTPException(401, "Autenticação obrigatória")
    if not hmac.compare_digest(values[0], "Bearer " + token):
        raise HTTPException(403, "Origem recusada")
    return instance, secret


def signature(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.digest(secret.encode("utf-8"), body, "sha256").hex()


async def read_event(request: Request, instance: str) -> bytes:
    if (request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json"
            or "content-encoding" in request.headers):
        raise HTTPException(415, "Envie JSON sem compressão")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "Evento excede o limite")
        raw.extend(chunk)
    try:
        event = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise HTTPException(400, "JSON inválido") from None
    if not isinstance(event, dict) or event.get("event") != "messages.upsert":
        raise HTTPException(400, "Evento inválido")
    if event.get("instance") != instance:
        raise HTTPException(403, "Instância recusada")
    data = event.get("data")
    key = data.get("key") if isinstance(data, dict) else None
    mid = key.get("id") if isinstance(key, dict) else None
    if not isinstance(mid, str) or not mid.strip() or not isinstance(data.get("message"), dict):
        raise HTTPException(400, "Mensagem inválida")
    return bytes(raw)


def create_app(*, transport: httpx.AsyncBaseTransport | None = None, destination: str = WEBHOOK) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with httpx.AsyncClient(transport=transport, timeout=10, trust_env=False,
                                     follow_redirects=False) as client:
            yield {"webhook": client}

    signer = FastAPI(lifespan=lifespan, openapi_url=None, redirect_slashes=False)

    @signer.post("/events/evolution")
    async def deliver(request: Request, credentials: tuple[str, str] = Depends(authenticate)):
        instance, secret = credentials
        body = await read_event(request, instance)
        # Só o destino interno recebe a assinatura. Não repasse cabeçalhos da origem.
        headers = {"Content-Type": "application/json", "X-Hub-Signature-256": signature(body, secret)}
        try:
            reply = await request.state.webhook.post(destination, content=body, headers=headers)
        except httpx.RequestError:
            logger.warning("Falha de comunicação com o webhook")
            raise HTTPException(502, "Webhook indisponível") from None
        # Não exponha corpo, cookies, Location ou detalhes de erro do receptor.
        if not reply.is_success:
            logger.warning("Webhook recusou a entrega (HTTP %d)", reply.status_code)
        return Response(status_code=502 if reply.is_redirect else reply.status_code)

    return signer


app = create_app()
