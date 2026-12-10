"""Integração com WhatsApp via Evolution API (MVP de teste).

Fluxo:
  WhatsApp -> Evolution API -> POST /webhooks/whatsapp (este módulo)
  -> BackgroundTasks roda o orquestrador -> resposta enviada de volta
  pela Evolution API (POST /message/sendText/{instance}).

O webhook responde em milissegundos: o trabalho pesado (orquestrador + LLM,
que pode levar até 10s) acontece em segundo plano, para respeitar o prazo
de 3 a 5 segundos que o WhatsApp espera.

Configuração por variáveis de ambiente (veja .env.example):
  EVOLUTION_API_URL   base da Evolution API (ex.: http://localhost:8080)
  EVOLUTION_API_KEY   chave da Evolution API (AUTHENTICATION_API_KEY)
  EVOLUTION_INSTANCE  nome da instância criada na Evolution API

Este módulo NÃO toca em número de telefone real nem lê QR code: a criação
da instância e a leitura do QR são passos do dono do número (docs/WHATSAPP_MVP.md).
"""
import logging
import os

import httpx
from fastapi import APIRouter, BackgroundTasks, Request

from app.agents.orchestrator import run_orchestrator

logger = logging.getLogger("atendeai.whatsapp")

EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL", "http://localhost:8080")
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "")
EVOLUTION_INSTANCE = os.getenv("EVOLUTION_INSTANCE", "atendeai")

router = APIRouter()


def extract_message_text(data: dict) -> str | None:
    """Extrai o texto da mensagem de um payload messages.upsert da Evolution."""
    message = data.get("message") or {}
    if isinstance(message.get("conversation"), str):
        return message["conversation"]
    extended = message.get("extendedTextMessage") or {}
    if isinstance(extended.get("text"), str):
        return extended["text"]
    for media_key in ("imageMessage", "videoMessage"):
        media = message.get(media_key) or {}
        if isinstance(media.get("caption"), str):
            return media["caption"]
    return None


def extract_sender_number(data: dict) -> str | None:
    """Extrai o número (só dígitos) do remoteJid; ignora grupos (@g.us)."""
    key = data.get("key") or {}
    remote_jid = key.get("remoteJid") or ""
    if remote_jid.endswith("@g.us"):
        return None
    number = remote_jid.split("@")[0]
    return number if number.isdigit() else None


def send_whatsapp_message(number: str, text: str) -> bool:
    """Envia um texto pelo WhatsApp via Evolution API. Retorna True se a
    Evolution aceitou o envio."""
    url = f"{EVOLUTION_API_URL.rstrip('/')}/message/sendText/{EVOLUTION_INSTANCE}"
    response = httpx.post(
        url,
        headers={"apikey": EVOLUTION_API_KEY, "Content-Type": "application/json"},
        json={"number": number, "text": text},
        timeout=15.0,
    )
    response.raise_for_status()
    logger.info("Resposta enviada para %s via Evolution (%s)", number, response.status_code)
    return True


def process_incoming_message(number: str, text: str) -> None:
    """Roda o orquestrador e envia a resposta. Executa em BackgroundTasks,
    fora do ciclo de resposta do webhook."""
    result = run_orchestrator(text)
    reply = result["suggested_reply"]
    if result["human_review_required"]:
        logger.info(
            "Mensagem de %s exige revisão humana (categoria %s); "
            "a resposta automática avisa o encaminhamento.",
            number,
            result["agents"]["customer"]["category"],
        )
    try:
        send_whatsapp_message(number, reply)
    except Exception:  # noqa: BLE001 - o webhook já respondeu; só registra
        logger.exception("Falha ao enviar resposta para %s via Evolution", number)


@router.post("/webhooks/whatsapp")
async def whatsapp_webhook(request: Request, background_tasks: BackgroundTasks):
    """Recebe eventos da Evolution API. Responde imediatamente (200) e
    processa a mensagem em segundo plano."""
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001 - corpo inválido não pode travar o webhook
        return {"status": "ignored", "reason": "invalid_json"}

    if not isinstance(payload, dict) or payload.get("event") != "messages.upsert":
        return {"status": "ignored", "event": payload.get("event") if isinstance(payload, dict) else None}

    data = payload.get("data") or {}
    key = data.get("key") or {}
    if key.get("fromMe"):
        return {"status": "ignored", "reason": "from_me"}

    number = extract_sender_number(data)
    text = extract_message_text(data)
    if not number or not text:
        return {"status": "ignored", "reason": "no_text"}

    background_tasks.add_task(process_incoming_message, number, text)
    return {"status": "received"}


@router.get("/webhooks/whatsapp")
def whatsapp_webhook_status():
    """Saúde do webhook (para conferir se a rota está no ar)."""
    return {"status": "ok", "instance": EVOLUTION_INSTANCE, "provider": "evolution"}
