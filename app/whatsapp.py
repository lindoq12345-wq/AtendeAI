"""Integração com WhatsApp via Evolution API (MVP de teste).

Fluxo:
  WhatsApp -> Evolution API -> POST /webhooks/whatsapp (este módulo)
  -> BackgroundTasks roda o orquestrador -> resposta enviada de volta
  pela Evolution API (POST /message/sendText/{instance}).

Fase 0 (recepção): primeira conversa do dia recebe boas-vindas com escopo,
limites e aviso anti-golpe do segmento; transbordo humano responde com
expectativa de fila e número de protocolo; fora do horário da equipe, a
resposta avisa o horário de retorno; mídia sem texto (foto/documento/áudio)
recebe confirmação em vez de silêncio. Textos e regras vêm da configuração
do cliente (config/cliente.json) e do segmento (app/segments.py).

A primeira conversa do dia vive em memória (janela de 24h); o sequencial
de protocolo e a fila de transbordo vivem em SQLite (app/handover.py) e
sobrevivem a reinícios.

Configuração por variáveis de ambiente (veja .env.example):
  EVOLUTION_API_URL   base da Evolution API (ex.: http://localhost:8080)
  EVOLUTION_API_KEY   chave da Evolution API (AUTHENTICATION_API_KEY)
  EVOLUTION_INSTANCE  nome da instância criada na Evolution API

Este módulo NÃO toca em número de telefone real nem lê QR code: a criação
da instância e a leitura do QR são passos do dono do número (docs/WHATSAPP_MVP.md).
"""
import logging
import os
from datetime import datetime, timedelta

import httpx
from fastapi import APIRouter, BackgroundTasks, Request

from app.agents.orchestrator import run_orchestrator
from app.client_config import is_business_hours, load_client_config, render_text
from app.handover import get_store, reset_store_cache
from app.segments import get_segment

logger = logging.getLogger("atendeai.whatsapp")

EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL", "http://localhost:8080")
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "")
EVOLUTION_INSTANCE = os.getenv("EVOLUTION_INSTANCE", "atendeai")

router = APIRouter()

# Estado em memória: último contato por número (janela de boas-vindas de
# 24h). O sequencial de protocolo vive no SQLite (app/handover.py) e não
# zera ao reiniciar a API.
_last_seen: dict[str, datetime] = {}
WELCOME_WINDOW = timedelta(hours=24)
MEDIA_KEYS = ("imageMessage", "documentMessage", "audioMessage", "videoMessage")


def reset_state() -> None:
    """Limpa o estado em memória (testes e reinício controlado).

    Não apaga o banco: o protocolo e a fila são persistentes por desenho.
    Os testes apontam ATENDEAI_DB_PATH para um arquivo temporário.
    """
    _last_seen.clear()
    reset_store_cache()


def next_protocol(now: datetime | None = None) -> str:
    """Próximo protocolo do dia, sequencial e persistido (SQLite)."""
    return get_store().next_protocol(now)


def is_first_contact(number: str, now: datetime | None = None) -> bool:
    now = now or datetime.now()
    last = _last_seen.get(number)
    _last_seen[number] = now
    return last is None or now - last >= WELCOME_WINDOW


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


def has_media(data: dict) -> bool:
    message = data.get("message") or {}
    return any(isinstance(message.get(key), dict) for key in MEDIA_KEYS)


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


def compose_reply(number: str, text: str, now: datetime | None = None, config: dict | None = None) -> str:
    """Monta a resposta final: boas-vindas (1ª conversa) + resposta do
    orquestrador ou transbordo com protocolo + aviso de fora de horário."""
    now = now or datetime.now()
    config = config or load_client_config()
    result = run_orchestrator(text, segment=config["segment"])
    category = result["agents"]["customer"]["category"]
    category_label = get_segment(config["segment"])["categories"].get(category, {}).get("label", "atendimento")

    protocol = ""
    if result["human_review_required"]:
        store = get_store()
        protocol = store.next_protocol(now)
        store.create_ticket(
            customer_number=number,
            category=category,
            message=text,
            suggested_reply=result["suggested_reply"],
            protocol=protocol,
            now=now,
        )
        logger.info(
            "Mensagem de %s exige revisão humana (categoria %s, protocolo %s); "
            "ticket criado na fila de transbordo.",
            number, category, protocol,
        )
        reply = render_text(config, "handoff", protocol=protocol, category_label=category_label)
        # A resposta do orquestrador pode trazer orientação importante
        # (ex.: urgência na clínica: procurar pronto atendimento/192).
        guidance = result["suggested_reply"]
        if guidance and guidance not in reply:
            reply = f"{guidance}\n\n{reply}"
    else:
        reply = result["suggested_reply"]

    if not is_business_hours(config, now):
        reply = f"{reply}\n\n{render_text(config, 'off_hours')}"

    if config.get("welcome_enabled", True) and is_first_contact(number, now):
        reply = f"{render_text(config, 'welcome')}\n\n{reply}"
    else:
        is_first_contact(number, now)

    store = get_store()
    store.record_message(customer_number=number, direction="in", text=text,
                         category=category, protocol=protocol, now=now)
    store.record_message(customer_number=number, direction="out", text=reply,
                         category=category, protocol=protocol, now=now)
    return reply


def process_incoming_message(number: str, text: str, now: datetime | None = None, config: dict | None = None) -> None:
    """Compõe e envia a resposta. Executa em BackgroundTasks, fora do ciclo
    de resposta do webhook."""
    reply = compose_reply(number, text, now=now, config=config)
    try:
        send_whatsapp_message(number, reply)
    except Exception:  # noqa: BLE001 - o webhook já respondeu; só registra
        logger.exception("Falha ao enviar resposta para %s via Evolution", number)


def process_incoming_media(number: str, now: datetime | None = None, config: dict | None = None) -> None:
    """Mídia sem texto: confirma o recebimento com protocolo (nada de silêncio)."""
    now = now or datetime.now()
    config = config or load_client_config()
    store = get_store()
    protocol = store.next_protocol(now)
    store.create_ticket(
        customer_number=number,
        category="atendimento",
        message="[mídia recebida sem texto]",
        protocol=protocol,
        now=now,
    )
    reply = render_text(config, "media_ack", protocol=protocol)
    if config.get("welcome_enabled", True) and is_first_contact(number, now):
        reply = f"{render_text(config, 'welcome')}\n\n{reply}"
    else:
        is_first_contact(number, now)
    store.record_message(customer_number=number, direction="in",
                         text="[mídia recebida sem texto]", protocol=protocol, now=now)
    store.record_message(customer_number=number, direction="out", text=reply,
                         protocol=protocol, now=now)
    try:
        send_whatsapp_message(number, reply)
    except Exception:  # noqa: BLE001
        logger.exception("Falha ao enviar confirmação de mídia para %s via Evolution", number)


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
    if not number:
        return {"status": "ignored", "reason": "no_text"}

    text = extract_message_text(data)
    if text:
        background_tasks.add_task(process_incoming_message, number, text)
        return {"status": "received"}
    if has_media(data):
        background_tasks.add_task(process_incoming_media, number)
        return {"status": "received", "media": True}
    return {"status": "ignored", "reason": "no_text"}


@router.get("/webhooks/whatsapp")
def whatsapp_webhook_status():
    """Saúde do webhook (para conferir se a rota está no ar)."""
    config = load_client_config()
    return {
        "status": "ok",
        "instance": EVOLUTION_INSTANCE,
        "provider": "evolution",
        "segment": config["segment"],
        "business_name": config["business_name"],
    }
