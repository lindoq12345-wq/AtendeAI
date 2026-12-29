"""Adaptador oficial da Meta Cloud API (WhatsApp Business Platform).

Fluxo:
  WhatsApp -> Meta Cloud API -> POST /webhooks/whatsapp (este módulo)
  -> BackgroundTasks roda o orquestrador -> resposta enviada de volta
  pela Graph API (POST /{PHONE_NUMBER_ID}/messages).

Ativação por variável de ambiente (veja .env.example):
  WHATSAPP_PROVIDER=meta   ativa o adaptador Meta; o padrão continua
                           sendo a Evolution API (WHATSAPP_PROVIDER=evolution
                           ou variável ausente) — nada muda para quem já
                           usa a Evolution.
  META_ACCESS_TOKEN        token da API (temporário de teste ou permanente)
  META_PHONE_NUMBER_ID     ID do número de telefone de teste
  META_WABA_ID             ID da conta do WhatsApp Business (registro)
  META_VERIFY_TOKEN        token de verificação do webhook (criado pelo dono)
  META_APP_SECRET          App Secret do aplicativo Meta (assina o webhook)
  META_GRAPH_API_VERSION   versão da Graph API (padrão: v27.0, a mais
                           recente em 04/11/2026)

Segurança (mesmas regras do webhook Evolution, plano de testes §1):
  - GET de verificação: só aceita hub.mode=subscribe com o verify token
    correto e devolve o hub.challenge como texto puro; qualquer outro
    caso é recusado com 403.
  - POST: sem App Secret configurado, o webhook fica indisponível
    (503, caso S10); sem assinatura, 401 (S1); assinatura inválida ou
    corpo alterado após assinar, 403 (S2/S9). Nada é processado antes
    da autenticação.
  - A assinatura é o HMAC-SHA256 do corpo bruto com o App Secret, no
    cabeçalho X-Hub-Signature-256 (sha256=<hex>), conferida em tempo
    constante.
  - Deduplicação pelo ID original da mensagem (wamid): a mesma reserva
    de entrega do webhook Evolution (claim_delivery) — uma reentrega
    do mesmo ID não cria outro ticket nem outra resposta (W5/W11).
  - Privacidade (S7/S8): as mensagens seguem pelo mesmo processamento
    do webhook Evolution — o bot nunca pede CPF no chat (só o nome
    completo, quando o fluxo pede identificação) e nenhum CPF ou senha
    é gravado. Os logs deste módulo registram só o número mascarado e
    o ID da mensagem; nunca o texto da mensagem nem os tokens.

Este módulo NÃO cria o aplicativo Meta nem o número de teste: esses
passos são do dono do número (docs/WHATSAPP_MVP.md, seção Meta).
"""
import hmac
import logging
import os

import httpx
from fastapi import HTTPException, Request

from app.handover import mask_number

logger = logging.getLogger("atendeai.meta")

GRAPH_API_BASE = "https://graph.facebook.com"
DEFAULT_GRAPH_API_VERSION = "v27.0"  # Versão mais recente da Graph API em 04/11/2026.
MAX_BODY = 1024 * 1024  # Eventos sem mídia em base64.
MEDIA_TYPES = ("image", "document", "audio", "video")


def whatsapp_provider() -> str:
    """Provedor de WhatsApp ativo: 'meta' ou 'evolution' (padrão)."""
    return (os.getenv("WHATSAPP_PROVIDER", "evolution") or "evolution").strip().lower() or "evolution"


def meta_phone_number_id() -> str:
    return os.getenv("META_PHONE_NUMBER_ID", "").strip()


def meta_graph_api_version() -> str:
    return (os.getenv("META_GRAPH_API_VERSION", "") or DEFAULT_GRAPH_API_VERSION).strip()


def meta_access_token() -> str:
    return os.getenv("META_ACCESS_TOKEN", "")


def meta_signature(body: bytes, app_secret: str) -> str:
    """Assinatura da Meta: sha256=<hex do HMAC-SHA256 do corpo bruto>."""
    return "sha256=" + hmac.digest(app_secret.encode("utf-8"), body, "sha256").hex()


async def authenticate_meta_webhook(request: Request) -> bytes:
    """Autentica os bytes recebidos antes de interpretar ou persistir o evento.

    S10: sem App Secret configurado, 503. S1: sem assinatura, 401.
    S2/S9: assinatura inválida ou corpo alterado após assinar, 403.
    Devolve o corpo bruto para o processamento (sem reler o JSON aqui).
    """
    secret = os.getenv("META_APP_SECRET", "")
    if not secret.strip():
        logger.error("Webhook Meta indisponível: App Secret não configurado")
        raise HTTPException(503, "Webhook indisponível")
    raw = await request.body()
    if len(raw) > MAX_BODY:
        logger.warning("Webhook Meta recusado: evento excede o limite")
        raise HTTPException(413, "Evento excede o limite")
    signatures = request.headers.getlist("X-Hub-Signature-256")
    if len(signatures) != 1 or not signatures[0].isascii():
        logger.warning("Webhook Meta recusado: assinatura ausente ou malformada")
        raise HTTPException(401, "Assinatura obrigatória")
    if not hmac.compare_digest(signatures[0], meta_signature(raw, secret)):
        logger.warning("Webhook Meta recusado: assinatura inválida")
        raise HTTPException(403, "Assinatura inválida")
    return raw


def verify_challenge(params) -> str | None:
    """Verificação GET do webhook da Meta.

    Devolve o hub.challenge quando hub.mode=subscribe e o verify token
    confere com META_VERIFY_TOKEN; devolve None quando a requisição
    não é uma verificação (o status do webhook segue normal); recusa
    com 403 quando a verificação é inválida.
    """
    if params.get("hub.mode") != "subscribe":
        return None
    token = os.getenv("META_VERIFY_TOKEN", "")
    challenge = params.get("hub.challenge") or ""
    if not token.strip() or not challenge or params.get("hub.verify_token") != token:
        logger.warning("Webhook Meta recusado: verificação inválida")
        raise HTTPException(403, "Verificação do webhook recusada")
    return challenge


def _extract_text(message: dict) -> str | None:
    """Texto da mensagem no formato oficial da Meta (texto ou legenda de mídia)."""
    if message.get("type") == "text":
        text = message.get("text") or {}
        if isinstance(text, dict) and isinstance(text.get("body"), str):
            return text["body"]
        return None
    if message.get("type") in MEDIA_TYPES:
        media = message.get(message["type"]) or {}
        if isinstance(media, dict) and isinstance(media.get("caption"), str):
            return media["caption"]
    return None


def _has_media(message: dict) -> bool:
    """Mídia sem texto (foto/documento/áudio/vídeo): confirma o recebimento."""
    return message.get("type") in MEDIA_TYPES


def extract_meta_messages(payload: dict) -> list[dict]:
    """Extrai as mensagens de entrada de um payload da Meta.

    Formato oficial: entry[].changes[].value.messages[] — cada mensagem
    traz 'from' (remetente), 'id' (wamid, o ID original para dedup) e
    'type'. Recibos de entrega (value.statuses) e mensagens sem
    remetente ou sem ID são ignorados. Devolve uma lista de dicts com
    'from' (só dígitos), 'id', 'text' (ou None) e 'has_media'.
    """
    messages: list[dict] = []
    if not isinstance(payload, dict):
        return messages
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or []:
            if not isinstance(change, dict) or change.get("field") != "messages":
                continue
            value = change.get("value") or {}
            if not isinstance(value, dict):
                continue
            for message in value.get("messages") or []:
                if not isinstance(message, dict):
                    continue
                sender = "".join(ch for ch in str(message.get("from") or "") if ch.isdigit())
                message_id = message.get("id")
                if not sender or not isinstance(message_id, str) or not message_id.strip():
                    continue
                text = _extract_text(message)
                has_media = _has_media(message)
                if not text and not has_media:
                    continue
                messages.append(
                    {"from": sender, "id": message_id, "text": text, "has_media": has_media}
                )
    return messages


def extract_meta_statuses(payload: dict) -> list[dict]:
    """Extrai os eventos de status (recibos) de um payload da Meta.

    Formato oficial: entry[].changes[].value.statuses[] — cada status
    traz 'status' (sent/delivered/read/failed) e, quando a entrega
    falhou, 'errors' com 'code' e 'message' (ex.: 130497, bloqueio de
    país). Devolve uma lista de dicts com 'status', 'code' e 'message'
    (os dois últimos None quando não há erro). Só serve para o log: o
    processamento nunca depende de um recibo.
    """
    statuses: list[dict] = []
    if not isinstance(payload, dict):
        return statuses
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or []:
            if not isinstance(change, dict) or change.get("field") != "messages":
                continue
            value = change.get("value") or {}
            if not isinstance(value, dict):
                continue
            for status in value.get("statuses") or []:
                if not isinstance(status, dict):
                    continue
                code = None
                message = None
                errors = status.get("errors") or []
                if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                    code = errors[0].get("code")
                    message = errors[0].get("message")
                statuses.append({"status": status.get("status"), "code": code, "message": message})
    return statuses


def _meta_error_detail(response: httpx.Response) -> str:
    """Detalhe do erro da Meta para o log: code, message, subcode, fbtrace_id.

    Só entram no log os campos de erro da Meta — nunca o token, o
    número completo nem o texto da mensagem.
    """
    try:
        error = (response.json() or {}).get("error") or {}
    except ValueError:
        return "corpo sem JSON"
    if not isinstance(error, dict):
        return "corpo sem JSON"
    parts = []
    for key in ("code", "message", "error_subcode", "fbtrace_id"):
        value = error.get(key)
        if value is not None and value != "":
            parts.append(f"{key}={value}")
    return ", ".join(parts) or "sem detalhe"


def normalize_br_mobile(number: str) -> str:
    """Normaliza um celular brasileiro para o formato E.164 com o 9.

    A Meta entrega o remetente do webhook como wa_id SEM o 9
    (ex.: 556281036811) e a lista de permitidos do número de teste
    compara o destinatário de forma exata com o número cadastrado
    COM o 9 (5562981036811) — enviar sem o 9 é recusado com 131030
    ("Recipient phone number not in allowed list"). Por isso, um
    número brasileiro de 12 dígitos (55 + DDD + 8 dígitos) cujo
    primeiro dígito após o DDD é 6, 7, 8 ou 9 (faixa de celular;
    fixo começa com 2–5) ganha o 9 de volta após o DDD. Números
    com 13 dígitos (já com o 9), fixos de 12 dígitos e números de
    outros países não mudam. O log de envio continua mascarado.
    """
    digits = "".join(ch for ch in str(number or "") if ch.isdigit())
    if len(digits) == 12 and digits.startswith("55") and digits[4] in "6789":
        return digits[:4] + "9" + digits[4:]
    return digits


def send_meta_message(number: str, text: str) -> bool:
    """Envia um texto pelo WhatsApp via Graph API. Retorna True se a
    Meta aceitou o envio (HTTP 2xx); qualquer erro levanta exceção e
    cai na fila de reenvio persistente (E7), como no envio Evolution."""
    number = normalize_br_mobile(number)
    phone_number_id = meta_phone_number_id()
    version = meta_graph_api_version()
    url = f"{GRAPH_API_BASE}/{version}/{phone_number_id}/messages"
    response = httpx.post(
        url,
        headers={
            "Authorization": f"Bearer {meta_access_token()}",
            "Content-Type": "application/json",
        },
        json={
            "messaging_product": "whatsapp",
            "to": number,
            "type": "text",
            "text": {"body": text, "preview_url": False},
        },
        timeout=15.0,
    )
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError:
        # Sem o status e o corpo do erro, o log era cego: não dava para
        # distinguir 401 (token) de 403 (app/permissão). O raise continua
        # — o outbox mantém o retry (E7).
        logger.error(
            "Envio via Meta recusado: status=%s erro=%s",
            response.status_code,
            _meta_error_detail(response),
        )
        raise
    logger.info("Resposta enviada para %s via Meta (%s)", mask_number(number), response.status_code)
    return True
