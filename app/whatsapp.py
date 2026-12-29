"""Integração com WhatsApp via Evolution API (MVP de teste) ou via
Meta Cloud API oficial (WHATSAPP_PROVIDER=meta, veja app/meta.py).

Fluxo Evolution (padrão):
  WhatsApp -> Evolution API -> POST /webhooks/whatsapp (este módulo)
  -> BackgroundTasks roda o orquestrador -> resposta enviada de volta
  pela Evolution API (POST /message/sendText/{instance}).

Fluxo Meta (WHATSAPP_PROVIDER=meta):
  WhatsApp -> Meta Cloud API -> POST /webhooks/whatsapp (verificação
  GET com hub.challenge; POST autenticado com X-Hub-Signature-256)
  -> BackgroundTasks roda o orquestrador -> resposta enviada de volta
  pela Graph API (POST /{PHONE_NUMBER_ID}/messages).

O processamento da mensagem (orquestrador, guia, identificação,
transbordo humano, protocolos, deduplicação e fila de reenvio) é o
mesmo nos dois provedores: só mudam a autenticação do webhook, o
formato do payload de entrada e o transporte de envio. O padrão
continua sendo a Evolution — nada muda para quem já usa a Evolution.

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
  ATENDEAI_WEBHOOK_SECRET  segredo do HMAC-SHA256 de entrada
  EVOLUTION_API_URL   base da Evolution API (ex.: http://localhost:8080)
  EVOLUTION_API_KEY   chave da Evolution API (AUTHENTICATION_API_KEY)
  EVOLUTION_INSTANCE  nome da instância criada na Evolution API
  WHATSAPP_PROVIDER   'evolution' (padrão) ou 'meta' — com 'meta', o
                      webhook e o envio usam a Meta Cloud API oficial
                      (variáveis META_* em app/meta.py).

Este módulo NÃO toca em número de telefone real nem lê QR code: a criação
da instância e a leitura do QR são passos do dono do número (docs/WHATSAPP_MVP.md).
"""
import asyncio
import hmac
import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import PlainTextResponse
from starlette.concurrency import run_in_threadpool

from app.agents.orchestrator import run_orchestrator
from app.client_config import is_business_hours, load_client_config, render_text
from app import diagnostico as diagnostico_module
from app.handover import get_store, mask_number, reset_store_cache
from app import remote as remote_module
from app.identification import IDENTIFICATION_REQUEST, extract_name
from app.meta import (
    authenticate_meta_webhook,
    extract_meta_messages,
    extract_meta_statuses,
    meta_phone_number_id,
    send_meta_message,
    verify_challenge,
    whatsapp_provider,
)
from app.segments import get_segment, requires_identification, segment_name
from app.triage import analyze_message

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


# Categorias de triagem do segmento suporte_tecnico que o guia cobre
# (os 5 grupos do MVP, seção 2.2). Sensíveis (acesso remoto, alteração
# de rede, reinício, pagamento) e "outros" NÃO entram no guia: seguem
# o fluxo normal do orquestrador (revisão humana).
GUIA_CATEGORIAS = ("impressora_scanner", "perifericos", "celular", "wifi_rede", "computador")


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
    if isinstance(extended, dict) and isinstance(extended.get("text"), str):
        return extended["text"]
    for media_key in ("imageMessage", "videoMessage"):
        media = message.get(media_key) or {}
        if isinstance(media, dict) and isinstance(media.get("caption"), str):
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
    logger.info("Resposta enviada para %s via Evolution (%s)", mask_number(number), response.status_code)
    return True


def _provider_sender():
    """Transporte de envio do provedor ativo (Meta ou Evolution)."""
    if whatsapp_provider() == "meta":
        return send_meta_message
    return send_whatsapp_message


def _provider_instance() -> str:
    """Chave da fila de saída do provedor ativo.

    Evolution: o nome da instância. Meta: o ID do número de telefone
    (ou 'meta', quando ainda não configurado) — a fila separa os
    envios por provedor, como já separava por instância.
    """
    if whatsapp_provider() == "meta":
        return meta_phone_number_id() or "meta"
    return EVOLUTION_INSTANCE


def _send_due() -> bool:
    config = load_client_config()
    return get_store().outbox.send_one(config["client_id"], _provider_instance(), _provider_sender())


async def _retry_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            if await run_in_threadpool(_send_due):
                continue
        except Exception:
            logger.exception("Falha ao consultar ou atualizar fila de saída")
        try:
            await asyncio.wait_for(stop.wait(), timeout=0.5)
        except asyncio.TimeoutError:
            pass


@asynccontextmanager
async def delivery_lifespan(app):
    """Retoma pendências na inicialização e termina o envio em curso ao sair."""
    stop = asyncio.Event()
    worker = asyncio.create_task(_retry_loop(stop))
    try:
        yield
    finally:
        stop.set()
        await worker


def _finish_reply(number: str, reply: str, *, category: str, protocol: str,
                  now: datetime, config: dict, faq_only: bool = False) -> tuple[str, str, str]:
    """Aplica avisos e devolve a resposta final com os dados do histórico."""
    if not faq_only and not is_business_hours(config, now):
        # O rodapé personalizado pode confirmar uma abertura. Sem protocolo
        # persistido, só o texto neutro do segmento é seguro.
        hours_config = config if protocol else {**config, "texts": {}}
        reply = f"{reply}\n\n{render_text(hours_config, 'off_hours')}"

    if not faq_only and is_first_contact(number, now) and config.get("welcome_enabled", True):
        reply = f"{render_text(config, 'welcome')}\n\n{reply}"

    return reply, category, protocol


def compose_reply(number: str, text: str, now: datetime | None = None, config: dict | None = None, message_id: str | None = None) -> str:
    """Uso local sem envio. Só o processamento do webhook alimenta a fila."""
    now = now or datetime.now()
    config = config or load_client_config()
    reply, category, protocol = _prepare_reply(number, text, now, config, message_id)
    try:
        get_store().record_exchange(customer_number=number, text=text, reply=reply,
                                    category=category, protocol=protocol, now=now,
                                    client_id=config.get("client_id", "default"))
    except Exception:
        logger.exception("Falha ao registrar histórico da conversa (resposta já montada)")
    return reply


def _prepare_reply(number: str, text: str, now: datetime, config: dict,
                   message_id: str | None) -> tuple[str, str, str]:
    """Monta a resposta final: boas-vindas (1ª conversa) + resposta do
    orquestrador ou transbordo com protocolo + aviso de fora de horário.

    ``message_id`` é o id da mensagem na Evolution: se o webhook chegar
    duplicado, o ticket não é criado duas vezes (o segundo envio devolve
    o ticket original, com o mesmo protocolo).

    Identificação do cliente (regra do call center, 14/12): o bot é sem
    memória — cada mensagem é classificada isoladamente. O ciclo é: o
    fluxo sensível pede o nome completo na resposta e o ticket nasce com
    a identificação pendente; quando o cliente responde com o nome, ele
    é registrado no ticket pendente daquele número (o bot já tem o
    número — esse é o telefone cadastrado). O bot nunca pede CPF no chat.

    Comandos da sessão remota (SIM / NÃO / ENCERRAR / "SIM, AUTORIZO
    CONTROLE" etc.) são interceptados antes do orquestrador, mas só
    quando há oferta pendente ou sessão ativa para esse número — um
    "SIM" solto, sem oferta, segue o fluxo normal do bot.
    """
    client_id = config.get("client_id", "default")
    # Comandos da sessão remota primeiro: só agem quando há oferta
    # pendente ou sessão ativa para esse número; um "SIM" solto segue o
    # fluxo normal. Depois, a identificação do cliente.
    remote_command = remote_module.handle_remote_command(number, text, client_id=client_id, now=now)
    if remote_command is not None:
        reply, protocol, category = remote_command
        if config.get("welcome_enabled", True) and is_first_contact(number, now):
            reply = f"{render_text(config, 'welcome')}\n\n{reply}"
        else:
            is_first_contact(number, now)
        # Sem aviso de fora de horário aqui: encerrar/aprovar uma
        # sessão não é pedido novo, é gestão da sessão em curso.
        return reply, category, protocol

    segment = config["segment"]
    store = get_store()

    # Guia de suporte no WhatsApp (v0.11.0, decisão do Lindoq): quando o
    # segmento do cliente é suporte_tecnico, o guia entra no webhook —
    # sem tirar o acesso por painel/API (POST /suporte/iniciar e
    # /suporte/responder continuam iguais). Duas portas de entrada:
    # (a) o cliente já está numa sessão de diagnóstico em andamento —
    # a resposta avança o diálogo (a memória do módulo impede
    # re-perguntar); (b) sem sessão ativa, a triagem caiu numa das 5
    # categorias do guia — abre o diálogo. Qualquer outro segmento ou
    # categoria segue o fluxo normal abaixo: a FAQ real, a
    # identificação e a sessão remota não mudam de comportamento.
    # O guia vem antes do bloco do nome: a resposta a uma pergunta do
    # guia ("não aparece", "só no celular") é do diálogo, não um nome.
    if segment_name(segment) == "suporte_tecnico":
        ativo = store.find_active_diagnostico(number, client_id)
        if ativo is not None:
            resultado = diagnostico_module.responder(
                store, number=number, message=text, client_id=client_id, now=now,
                message_id=message_id)
            return _finish_reply(number, resultado["reply"],
                                 category=resultado["categoria"], protocol=resultado["protocol"],
                                 now=now, config=config)
        if analyze_message(text, segment=segment)["category"] in GUIA_CATEGORIAS:
            resultado = diagnostico_module.iniciar(
                store, number=number, message=text, client_id=client_id, now=now,
                message_id=message_id)
            return _finish_reply(number, resultado["reply"],
                                 category=resultado["categoria"], protocol=resultado["protocol"],
                                 now=now, config=config)

    # O nome chega numa mensagem isolada, depois do pedido: se parece um
    # nome completo e não é um pedido conhecido, registra no ticket
    # pendente deste número (ou só anota na conversa, se não há ticket).
    name = extract_name(text)
    if name is not None and analyze_message(text, segment=segment)["category"] == "outros":
        first_name = name.split()[0]
        pending = store.find_open_ticket_without_name(number, client_id)
        if pending is not None:
            store.set_customer_name(pending["protocol"], name, now=now)
            reply = (
                f"Obrigado, {first_name}! Registrei seu nome completo no seu "
                f"atendimento (protocolo {pending['protocol']}). Nossa equipe já tem "
                "seus dados para retornar por este mesmo número."
            )
            return _finish_reply(number, reply, category=pending["category"],
                                 protocol=pending["protocol"], now=now, config=config)
        if store.latest_customer_name(number, client_id) is not None:
            reply = f"Obrigado, {first_name}! Seu nome já está registrado no seu atendimento."
        else:
            # Sem ticket aberto (ex.: 2ª via e Wi-Fi respondem pela FAQ,
            # sem ticket): o nome fica no histórico da conversa. Não há
            # cadastro de clientes — o próximo ticket ainda vai pedir o
            # nome; persistir o nome por número é passo futuro, com o CRM.
            reply = f"Obrigado, {first_name}! Anotei seu nome aqui na conversa."
        return _finish_reply(number, reply, category="outros", protocol="", now=now, config=config)

    result = run_orchestrator(text, segment=config["segment"])
    category = result["agents"]["customer"]["category"]
    category_label = get_segment(config["segment"])["categories"].get(category, {}).get("label", "atendimento")

    protocol = ""
    if result["human_review_required"]:
        try:
            ticket = store.create_ticket(
                customer_number=number,
                category=category,
                message=text,
                suggested_reply=result["suggested_reply"],
                review_reason=result.get("review_reason") or "",
                message_id=message_id,
                client_id=client_id,
                # Nome já registrado num ticket aberto deste número: o
                # ticket novo herda — o cliente não é perguntado de novo.
                customer_name=store.latest_customer_name(number, client_id),
                now=now,
            )
            protocol = ticket["protocol"]
        except Exception:  # noqa: BLE001 - banco fora não pode calar o atendimento
            logger.exception("Falha ao persistir ticket de transbordo (protocolo não gerado)")
            protocol = ""
        if protocol:
            logger.info(
                "Mensagem de %s exige revisão humana (categoria %s, protocolo %s); "
                "ticket criado na fila de transbordo.",
                mask_number(number), category, protocol,
            )
            reply = render_text(config, "handoff", protocol=protocol, category_label=category_label)
        else:
            # Sem protocolo persistido, nunca dizer que está "na fila":
            # a equipe é avisada pelo log e o cliente recebe a orientação
            # do orquestrador, sem número de protocolo inventado.
            reply = (
                "Não consegui registrar seu pedido na fila agora. "
                "Envie sua mensagem novamente em alguns minutos."
            )
        # A resposta do orquestrador pode trazer orientação importante
        # (ex.: urgência na clínica: procurar pronto atendimento/192).
        guidance = result["suggested_reply"]
        if protocol and guidance and guidance not in reply:
            reply = f"{guidance}\n\n{reply}"
        # Guia não resolveu e o problema é no equipamento do cliente:
        # oferece a sessão remota (só em visualização). Nunca para
        # fatura/pagamento/cancelamento nem para sintoma de rede externa
        # (ver app/remote.py). A oferta é registrada uma só vez por
        # ticket; webhook duplicado não oferece de novo.
        if protocol and remote_module.maybe_offer_remote(protocol, category, text, now=now):
            reply = f"{reply}\n\n{remote_module.OFFER_TEXT}"
    else:
        reply = result["suggested_reply"]

    # Fluxos que pedem identificação (provedor: negociação, contestação,
    # 2ª via, troca de senha do Wi-Fi): a resposta pede o nome completo.
    # Se o nome já está registrado num ticket aberto deste número, não
    # pergunta de novo.
    # Fora do expediente, a orientação pública basta para a FAQ do provedor.
    # Sem abrir um chamado, não pedir dados nem acrescentar confirmação.
    faq_only = (
        segment in {"provedor", "suporte_tecnico"}
        and not result["human_review_required"]
        and not is_business_hours(config, now)
        and bool(result.get("faq_reference"))
    )
    if faq_only:
        reply = result["faq_reference"]["answer"]
    elif requires_identification(segment, category) and store.latest_customer_name(number, client_id) is None:
        reply = f"{reply}\n\n{IDENTIFICATION_REQUEST}"

    return _finish_reply(number, reply, category=category,
                         protocol=protocol, now=now, config=config, faq_only=faq_only)


def _queue_and_send(number: str, text: str, reply: str, *, category: str, protocol: str,
                    client_id: str, now: datetime, message_id: str | None) -> None:
    store = get_store()
    # Chamadas diretas de simulação podem não informar o ID. O webhook sempre exige um.
    reply_id = store.record_exchange(
        customer_number=number, text=text, reply=reply, category=category,
        protocol=protocol, client_id=client_id, now=now,
        message_id=message_id or uuid4().hex, instance=_provider_instance(),
    )
    if reply_id is not None:
        sent = store.outbox.send_one(client_id, _provider_instance(), _provider_sender(), reply_id)
        logger.info("Resposta enfileirada: reply_id=%s enviado=%s", reply_id, sent)
    else:
        # record_exchange devolve None quando já existe linha no outbox
        # para (client_id, message_id): sem este log, a resposta sumia
        # em silêncio entre o processamento e o envio.
        logger.info("Resposta sem reply_id: wamid=%s não enviada", message_id or "sem-id")


def process_incoming_message(number: str, text: str, now: datetime | None = None, config: dict | None = None, message_id: str | None = None) -> None:
    """Compõe e envia a resposta. Executa em BackgroundTasks, fora do ciclo
    de resposta do webhook."""
    now = now or datetime.now()
    config = config or load_client_config()
    # Nunca o texto da mensagem nem o número completo — só o wamid e o
    # número mascarado, para provar que o background rodou.
    logger.info("Processando mensagem: wamid=%s de=%s", message_id or "sem-id", mask_number(number))
    reply, category, protocol = _prepare_reply(number, text, now, config, message_id)
    _queue_and_send(number, text, reply, category=category, protocol=protocol,
                    client_id=config.get("client_id", "default"), now=now, message_id=message_id)


def process_incoming_media(number: str, now: datetime | None = None, config: dict | None = None, message_id: str | None = None) -> None:
    """Mídia sem texto: confirma o recebimento com protocolo (nada de silêncio).

    Gera ticket na categoria ``midia`` — sem ele, o protocolo ficaria
    órfão (número dado ao cliente sem nada na fila para a equipe ver).
    """
    now = now or datetime.now()
    config = config or load_client_config()
    client_id = config.get("client_id", "default")
    store = get_store()
    try:
        ticket = store.create_ticket(
            customer_number=number,
            category="midia",
            message="[mídia recebida sem texto]",
            review_reason="Mídia recebida sem texto; um humano precisa abrir o anexo.",
            message_id=message_id,
            client_id=client_id,
            now=now,
        )
        protocol = ticket["protocol"]
    except Exception:  # noqa: BLE001 - banco fora não pode calar o atendimento
        logger.exception("Falha ao persistir ticket de mídia (protocolo não gerado)")
        protocol = ""
    reply = render_text(config, "media_ack", protocol=protocol) if protocol else (
        "Recebi sua mídia. Não consegui registrar na fila agora. Tente novamente em alguns minutos."
    )
    if config.get("welcome_enabled", True) and is_first_contact(number, now):
        reply = f"{render_text(config, 'welcome')}\n\n{reply}"
    else:
        is_first_contact(number, now)
    _queue_and_send(number, "[mídia recebida sem texto]", reply, category="midia",
                    protocol=protocol, client_id=client_id, now=now, message_id=message_id)


async def _authenticate_webhook(request: Request) -> None:
    """Autentica os bytes recebidos antes de interpretar ou persistir o evento."""
    secret = os.getenv("ATENDEAI_WEBHOOK_SECRET", "")
    if not secret.strip():
        logger.error("Webhook indisponível: segredo de entrada não configurado")
        raise HTTPException(503, "Webhook indisponível")
    signatures = request.headers.getlist("X-Hub-Signature-256")
    if len(signatures) != 1 or not signatures[0].isascii():
        logger.warning("Webhook recusado: assinatura ausente ou malformada")
        raise HTTPException(401, "Assinatura obrigatória")
    digest = hmac.digest(secret.encode("utf-8"), await request.body(), "sha256").hex()
    if not hmac.compare_digest(signatures[0], "sha256=" + digest):
        logger.warning("Webhook recusado: assinatura inválida")
        raise HTTPException(403, "Assinatura inválida")


def _reserve_delivery(message_id: str) -> dict | None:
    # A tarefa usa a mesma configuração da reserva, mesmo se o arquivo mudar.
    config = load_client_config()
    if get_store().claim_delivery(config["client_id"], message_id):
        return config
    return None


async def _meta_webhook(request: Request, background_tasks: BackgroundTasks):
    """Agenda cada mensagem autenticada da Meta no máximo uma vez.

    Autenticação com o App Secret (X-Hub-Signature-256); deduplicação
    pelo ID original da mensagem (wamid); o processamento é o mesmo
    do webhook Evolution — só o formato de entrada muda.
    """
    import json

    raw = await authenticate_meta_webhook(request)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001 - corpo inválido não pode travar o webhook
        return {"status": "ignored", "reason": "invalid_json"}

    messages = extract_meta_messages(payload)
    statuses = extract_meta_statuses(payload)
    # Antes, todo descarte aqui devolvia 200 OK sem logar nada: não dava
    # para saber se a mensagem chegou, se era só um recibo de entrega ou
    # se a entrega falhou na Meta (ex.: 130497, bloqueio de país).
    logger.info("Webhook Meta recebido: mensagens=%d statuses=%d", len(messages), len(statuses))
    for status in statuses:
        detail = (
            f"code={status['code']} message={status['message']}"
            if status["code"] is not None
            else "sem erro"
        )
        logger.info("Webhook Meta status: status=%s erro=%s", status["status"], detail)
    if not messages:
        return {"status": "ignored", "reason": "no_messages"}
    received = 0
    media = False
    for message in messages:
        try:
            config = await run_in_threadpool(_reserve_delivery, message["id"])
        except (sqlite3.Error, OSError) as exc:
            logger.error("Webhook Meta indisponível: falha ao reservar evento")
            raise HTTPException(503, "Webhook indisponível") from exc
        if config is None:
            logger.info("Webhook Meta duplicata: wamid=%s", message["id"])
            continue
        received += 1
        logger.info("Webhook Meta agendada: wamid=%s", message["id"])
        if message["text"]:
            background_tasks.add_task(
                process_incoming_message, message["from"], message["text"],
                config=config, message_id=message["id"])
        elif message["has_media"]:
            media = True
            background_tasks.add_task(
                process_incoming_media, message["from"], config=config, message_id=message["id"])
    if received == 0:
        return {"status": "ignored", "reason": "duplicate"}
    return {"status": "received", "media": media} if media else {"status": "received"}


@router.post("/webhooks/whatsapp")
async def whatsapp_webhook(request: Request, background_tasks: BackgroundTasks):
    """Agenda cada mensagem autenticada no máximo uma vez.

    Com WHATSAPP_PROVIDER=meta, o evento vem da Meta Cloud API
    (formato oficial); com o padrão, da Evolution API. A autenticação
    e a deduplicação seguem as mesmas regras nos dois provedores.
    """
    if whatsapp_provider() == "meta":
        return await _meta_webhook(request, background_tasks)
    await _authenticate_webhook(request)
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001 - corpo inválido não pode travar o webhook
        return {"status": "ignored", "reason": "invalid_json"}

    if not isinstance(payload, dict) or payload.get("event") != "messages.upsert":
        return {"status": "ignored", "event": payload.get("event") if isinstance(payload, dict) else None}

    data = payload.get("data") or {}
    if not isinstance(data, dict):
        return {"status": "ignored", "reason": "invalid_data"}
    key = data.get("key") or {}
    if not isinstance(key, dict) or not isinstance(key.get("remoteJid"), str):
        return {"status": "ignored", "reason": "invalid_key"}
    if key.get("fromMe"):
        return {"status": "ignored", "reason": "from_me"}

    number = extract_sender_number(data)
    if not number:
        return {"status": "ignored", "reason": "no_text"}

    if not isinstance(data.get("message"), dict):
        return {"status": "ignored", "reason": "no_text"}
    text = extract_message_text(data)
    if not text and not has_media(data):
        return {"status": "ignored", "reason": "no_text"}

    message_id = key.get("id")
    if not isinstance(message_id, str) or not message_id.strip():
        raise HTTPException(400, "Mensagem sem identificador")
    try:
        config = await run_in_threadpool(_reserve_delivery, message_id)
    except (sqlite3.Error, OSError) as exc:
        logger.error("Webhook indisponível: falha ao reservar evento")
        raise HTTPException(503, "Webhook indisponível") from exc
    if config is None:
        return {"status": "ignored", "reason": "duplicate"}
    if text:
        background_tasks.add_task(process_incoming_message, number, text, config=config, message_id=message_id)
        return {"status": "received"}
    background_tasks.add_task(process_incoming_media, number, config=config, message_id=message_id)
    return {"status": "received", "media": True}


@router.get("/webhooks/whatsapp")
def whatsapp_webhook_status(request: Request):
    """Saúde do webhook (para conferir se a rota está no ar).

    Com WHATSAPP_PROVIDER=meta e os parâmetros hub.* da Meta, esta
    rota faz a verificação do webhook: devolve o hub.challenge como
    texto puro quando o verify token confere (403 quando não confere).
    Sem os parâmetros, devolve o status do provedor ativo.
    """
    if whatsapp_provider() == "meta":
        challenge = verify_challenge(request.query_params)
        if challenge is not None:
            return PlainTextResponse(challenge)
    config = load_client_config()
    return {
        "status": "ok",
        "instance": _provider_instance(),
        "provider": whatsapp_provider(),
        "segment": config["segment"],
        "business_name": config["business_name"],
    }
