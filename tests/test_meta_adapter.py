"""Testes do adaptador oficial da Meta Cloud API.

Nenhum teste chama a Meta nem o WhatsApp de verdade: o envio pela
Graph API é substituído por um fake e o webhook recebe eventos
assinados com um App Secret fictício. O TestClient executa as
BackgroundTasks antes de devolver a resposta, então dá para afirmar
o que foi enviado — como nos testes do webhook Evolution.
"""
import hmac
import json
import logging
import secrets

import httpx
import pytest

import app.meta as meta
import app.whatsapp as whatsapp
from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)

SENDER_NUMBER = "5562981036811"
PHONE_NUMBER_ID = "123456789012345"
WABA_ID = "987654321098765"


@pytest.fixture
def meta_env(monkeypatch):
    """Provedor Meta ativo, com credenciais fictícias (nunca reais)."""
    monkeypatch.setenv("WHATSAPP_PROVIDER", "meta")
    monkeypatch.setenv("META_APP_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("META_VERIFY_TOKEN", "token-verificacao-teste")
    monkeypatch.setenv("META_PHONE_NUMBER_ID", PHONE_NUMBER_ID)
    monkeypatch.setenv("META_WABA_ID", WABA_ID)
    monkeypatch.setenv("META_ACCESS_TOKEN", "token-acesso-teste")
    monkeypatch.setenv("META_GRAPH_API_VERSION", "v27.0")


@pytest.fixture
def post_meta(monkeypatch):
    """Assina os bytes com o App Secret fictício, como a Meta assina."""
    secret = secrets.token_hex(32)
    monkeypatch.setenv("META_APP_SECRET", secret)

    def post(payload, raw=None):
        body = raw if raw is not None else json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")).encode()
        digest = hmac.digest(secret.encode(), body, "sha256").hex()
        return client.post(
            "/webhooks/whatsapp", content=body,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={digest}"},
        )

    return post


def _meta_message(text=None, message_id="wamid.HBgMTESTE1", sender=SENDER_NUMBER, media=False):
    if media:
        message = {
            "from": sender, "id": message_id, "timestamp": "1733836800",
            "type": "image",
            "image": {"mime_type": "image/jpeg", "sha256": "abc", "id": "midia-1"},
        }
    else:
        message = {
            "from": sender, "id": message_id, "timestamp": "1733836800",
            "type": "text", "text": {"body": text},
        }
    return message


def _meta_payload(*messages):
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": WABA_ID,
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": "5562900000000", "phone_number_id": PHONE_NUMBER_ID},
                    "contacts": [{"profile": {"name": "Cliente Teste"}, "wa_id": SENDER_NUMBER}],
                    "messages": list(messages),
                },
            }],
        }],
    }


def test_get_verificacao_devolve_challenge(meta_env):
    response = client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "token-verificacao-teste",
                "hub.challenge": "desafio-123"},
    )
    assert response.status_code == 200
    assert response.text == "desafio-123"


def test_get_verificacao_token_errado(meta_env):
    response = client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "token-errado",
                "hub.challenge": "desafio-123"},
    )
    assert response.status_code == 403


def test_get_verificacao_sem_token_configurado(meta_env, monkeypatch):
    monkeypatch.delenv("META_VERIFY_TOKEN")
    response = client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "token-verificacao-teste",
                "hub.challenge": "desafio-123"},
    )
    assert response.status_code == 403


def test_get_status_meta_sem_hub(meta_env):
    response = client.get("/webhooks/whatsapp")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["provider"] == "meta"
    assert body["instance"] == PHONE_NUMBER_ID


def test_provider_padrao_e_evolution(monkeypatch):
    monkeypatch.delenv("WHATSAPP_PROVIDER", raising=False)
    response = client.get("/webhooks/whatsapp")
    assert response.status_code == 200
    assert response.json()["provider"] == "evolution"


def test_post_meta_sem_assinatura(meta_env):
    response = client.post(
        "/webhooks/whatsapp", content=b"{}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 401


def test_post_meta_assinatura_invalida(meta_env, post_meta):
    body = json.dumps(_meta_payload(_meta_message("Olá")), ensure_ascii=False).encode()
    response = client.post(
        "/webhooks/whatsapp", content=body,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=assinatura-falsa"},
    )
    assert response.status_code == 403


def test_post_meta_sem_app_secret(meta_env, monkeypatch):
    monkeypatch.delenv("META_APP_SECRET")
    response = client.post(
        "/webhooks/whatsapp", content=b"{}",
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=qualquer"},
    )
    assert response.status_code == 503


def test_post_meta_corpo_alterado_apos_assinar(meta_env):
    # S9: assina o corpo original e entrega o corpo alterado — a
    # assinatura original não pode validar o corpo alterado.
    import os

    secret = os.environ["META_APP_SECRET"]
    payload = _meta_payload(_meta_message("Meu pedido está atrasado"))
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    digest = hmac.digest(secret.encode(), body, "sha256").hex()
    tampered = body.replace(b"atrasado", b"adiantado")
    response = client.post(
        "/webhooks/whatsapp", content=tampered,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={digest}"},
    )
    assert response.status_code == 403


def test_post_meta_texto_recebido_e_respondido(meta_env, post_meta, monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_meta_message", lambda number, text: sent.append((number, text)) or True)

    response = post_meta(_meta_payload(
        _meta_message("Meu pedido está atrasado e ainda não chegou")))
    assert response.status_code == 200
    assert response.json() == {"status": "received"}

    assert len(sent) == 1
    number, text = sent[0]
    assert number == SENDER_NUMBER
    assert "acompanhar o status do pedido" in text
    # S7: o bot nunca pede CPF no chat.
    assert "CPF" not in text


def test_post_meta_duplicata_wamid(meta_env, post_meta, monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_meta_message", lambda number, text: sent.append((number, text)) or True)

    payload = _meta_payload(_meta_message("Meu pedido está atrasado e ainda não chegou"))
    first = post_meta(payload)
    assert first.status_code == 200
    assert first.json() == {"status": "received"}
    second = post_meta(payload)
    assert second.status_code == 200
    assert second.json()["status"] == "ignored"
    assert second.json()["reason"] == "duplicate"
    assert len(sent) == 1


def test_post_meta_duas_mensagens_distintas(meta_env, post_meta, monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_meta_message", lambda number, text: sent.append((number, text)) or True)

    payload = _meta_payload(
        _meta_message("Meu pedido está atrasado e ainda não chegou", message_id="wamid.HBgMTESTE1"),
        _meta_message("Meu pedido veio errado", message_id="wamid.HBgMTESTE2"),
    )
    response = post_meta(payload)
    assert response.status_code == 200
    assert response.json() == {"status": "received"}
    assert len(sent) == 2
    assert {number for number, _ in sent} == {SENDER_NUMBER}


def test_post_meta_statuses_ignorado(meta_env, post_meta, monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_meta_message", lambda number, text: sent.append((number, text)) or True)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": WABA_ID,
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": "5562900000000", "phone_number_id": PHONE_NUMBER_ID},
                    "statuses": [{
                        "id": "wamid.HBgMTESTE1", "status": "delivered",
                        "timestamp": "1733836800", "recipient_id": SENDER_NUMBER,
                    }],
                },
            }],
        }],
    }
    response = post_meta(payload)
    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert sent == []


def test_post_meta_midia_sem_texto(meta_env, post_meta, monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_meta_message", lambda number, text: sent.append((number, text)) or True)

    response = post_meta(_meta_payload(_meta_message(media=True)))
    assert response.status_code == 200
    assert response.json()["status"] == "received"
    assert len(sent) == 1
    assert sent[0][0] == SENDER_NUMBER
    assert "CPF" not in sent[0][1]


def test_post_meta_payload_evolution_ignorado(meta_env, post_meta, monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_meta_message", lambda number, text: sent.append((number, text)) or True)

    evolution_payload = {
        "event": "messages.upsert", "instance": "atendeai",
        "data": {
            "key": {"remoteJid": f"{SENDER_NUMBER}@s.whatsapp.net", "fromMe": False, "id": "MSG1"},
            "message": {"conversation": "Meu pedido está atrasado"},
        },
    }
    response = post_meta(evolution_payload)
    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert sent == []


def test_send_meta_message_chama_graph_api(meta_env, monkeypatch):
    calls = []

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "headers": headers, "json": json})
        return FakeResponse()

    monkeypatch.setattr(meta.httpx, "post", fake_post)

    assert meta.send_meta_message(SENDER_NUMBER, "Olá!") is True
    assert len(calls) == 1
    assert calls[0]["url"] == f"https://graph.facebook.com/v27.0/{PHONE_NUMBER_ID}/messages"
    assert calls[0]["headers"]["Authorization"] == "Bearer token-acesso-teste"
    assert calls[0]["json"] == {
        "messaging_product": "whatsapp",
        "to": SENDER_NUMBER,
        "type": "text",
        "text": {"body": "Olá!", "preview_url": False},
    }


@pytest.mark.parametrize(
    "entrada,esperado",
    [
        ("556281036811", "5562981036811"),  # wa_id sem o 9 -> com o 9
        ("5562981036811", "5562981036811"),  # já com o 9, não muda
        ("556291234567", "5562991234567"),  # celular, 5º dígito 9
        ("556232223344", "556232223344"),  # fixo, 5º dígito 3, não muda
        ("15551234567", "15551234567"),  # outro país, não muda
    ],
)
def test_normalize_br_mobile(entrada, esperado):
    assert meta.normalize_br_mobile(entrada) == esperado


def test_send_meta_message_normaliza_celular_br_sem_o_9(meta_env, monkeypatch):
    calls = []

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "headers": headers, "json": json})
        return FakeResponse()

    monkeypatch.setattr(meta.httpx, "post", fake_post)

    # O webhook entrega o remetente como wa_id sem o 9; o envio tem
    # que recolocar o 9, senão a Meta recusa com 131030.
    assert meta.send_meta_message("556281036811", "Olá!") is True
    assert len(calls) == 1
    assert calls[0]["json"]["to"] == "5562981036811"


def _meta_error_post(status_code, error_body):
    """Fake da Graph API que devolve um erro HTTP real da Meta (sem rede)."""

    def fake_post(url, headers=None, json=None, timeout=None):
        return httpx.Response(
            status_code,
            json={"error": error_body},
            request=httpx.Request("POST", url),
        )

    return fake_post


@pytest.mark.parametrize(
    "status_code,error_body",
    [
        (401, {"message": "Invalid OAuth access token.", "type": "OAuthException",
               "code": 190, "error_subcode": 1234567, "fbtrace_id": "TRACE401"}),
        (403, {"message": "(#200) Requires whatsapp_business_messaging permission.",
               "type": "OAuthException", "code": 200, "fbtrace_id": "TRACE403"}),
    ],
)
def test_send_meta_message_erro_http_registra_status_e_codigo(
    meta_env, monkeypatch, caplog, status_code, error_body
):
    monkeypatch.setattr(meta.httpx, "post", _meta_error_post(status_code, error_body))
    with caplog.at_level(logging.ERROR, logger="atendeai.meta"):
        with pytest.raises(httpx.HTTPStatusError):
            meta.send_meta_message(SENDER_NUMBER, "Olá!")
    logged = " ".join(record.getMessage() for record in caplog.records)
    assert str(status_code) in logged
    assert f"code={error_body['code']}" in logged
    assert f"fbtrace_id={error_body['fbtrace_id']}" in logged
    # O token nunca vai para o log.
    assert "token-acesso-teste" not in logged


def test_extract_meta_messages_ignora_sem_remetente_ou_id():
    payload = _meta_payload(
        _meta_message("Válida", message_id="wamid.HBgMTESTE1"),
        {"from": "", "id": "wamid.HBgMTESTE2", "type": "text", "text": {"body": "Sem remetente"}},
        {"from": SENDER_NUMBER, "id": "", "type": "text", "text": {"body": "Sem ID"}},
        {"from": SENDER_NUMBER, "id": "wamid.HBgMTESTE3", "type": "reaction",
         "reaction": {"message_id": "wamid.HBgMTESTE1", "emoji": "👍"}},
    )
    messages = meta.extract_meta_messages(payload)
    assert [m["id"] for m in messages] == ["wamid.HBgMTESTE1"]
    assert messages[0]["from"] == SENDER_NUMBER
    assert messages[0]["text"] == "Válida"


def _meta_status(status, code=None, message=None, message_id="wamid.HBgMTESTE1"):
    status_obj = {
        "id": message_id, "status": status,
        "timestamp": "1733836800", "recipient_id": SENDER_NUMBER,
    }
    if code is not None:
        status_obj["errors"] = [{"code": code, "message": message or "", "error_data": {}}]
    return status_obj


def _meta_payload_com_status(messages, statuses):
    payload = _meta_payload(*messages)
    payload["entry"][0]["changes"][0]["value"]["statuses"] = statuses
    return payload


def test_extract_meta_statuses_extracao_de_erro():
    payload = _meta_payload_com_status(
        [],
        [
            _meta_status("failed", code=130497,
                         message="Business account is restricted from messaging users in this country."),
            _meta_status("delivered", message_id="wamid.HBgMTESTE2"),
        ],
    )
    statuses = meta.extract_meta_statuses(payload)
    assert len(statuses) == 2
    assert statuses[0] == {
        "status": "failed", "code": 130497,
        "message": "Business account is restricted from messaging users in this country.",
    }
    assert statuses[1] == {"status": "delivered", "code": None, "message": None}


def test_webhook_meta_loga_contagem_e_status_falha(meta_env, post_meta, monkeypatch, caplog):
    sent = []
    monkeypatch.setattr(whatsapp, "send_meta_message", lambda number, text: sent.append((number, text)) or True)

    payload = _meta_payload_com_status(
        [_meta_message("Meu pedido está atrasado e ainda não chegou")],
        [_meta_status("failed", code=130497,
                      message="Business account is restricted from messaging users in this country.")],
    )
    with caplog.at_level(logging.INFO, logger="atendeai.whatsapp"):
        response = post_meta(payload)
    assert response.status_code == 200
    assert response.json() == {"status": "received"}
    assert len(sent) == 1

    logged = " ".join(record.getMessage() for record in caplog.records)
    assert "Webhook Meta recebido: mensagens=1 statuses=1" in logged
    assert "Webhook Meta status: status=failed" in logged
    assert "code=130497" in logged
    # O texto da mensagem e o número completo nunca vão para o log.
    assert "Meu pedido está atrasado" not in logged
    assert SENDER_NUMBER not in logged


def test_webhook_meta_somente_status_falha_loga_erro_e_nao_agenda(
    meta_env, post_meta, monkeypatch, caplog
):
    sent = []
    monkeypatch.setattr(whatsapp, "send_meta_message", lambda number, text: sent.append((number, text)) or True)

    payload = _meta_payload_com_status(
        [],
        [_meta_status("failed", code=130497,
                      message="Business account is restricted from messaging users in this country.")],
    )
    with caplog.at_level(logging.INFO, logger="atendeai.whatsapp"):
        response = post_meta(payload)
    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert response.json()["reason"] == "no_messages"
    assert sent == []

    logged = " ".join(record.getMessage() for record in caplog.records)
    assert "Webhook Meta recebido: mensagens=0 statuses=1" in logged
    assert "Webhook Meta status: status=failed" in logged
    assert "code=130497" in logged


def test_webhook_meta_duplicata_loga_duplicata(meta_env, post_meta, monkeypatch, caplog):
    sent = []
    monkeypatch.setattr(whatsapp, "send_meta_message", lambda number, text: sent.append((number, text)) or True)

    payload = _meta_payload(_meta_message("Meu pedido está atrasado e ainda não chegou"))
    with caplog.at_level(logging.INFO, logger="atendeai.whatsapp"):
        first = post_meta(payload)
        second = post_meta(payload)
    assert first.json() == {"status": "received"}
    assert second.json()["status"] == "ignored"
    assert second.json()["reason"] == "duplicate"
    assert len(sent) == 1

    logged = " ".join(record.getMessage() for record in caplog.records)
    assert "Webhook Meta duplicata: wamid=wamid.HBgMTESTE1" in logged
    assert "Webhook Meta agendada: wamid=wamid.HBgMTESTE1" in logged


def test_webhook_meta_loga_processamento_e_reply_id(meta_env, post_meta, monkeypatch, caplog):
    sent = []
    monkeypatch.setattr(whatsapp, "send_meta_message", lambda number, text: sent.append((number, text)) or True)

    with caplog.at_level(logging.INFO, logger="atendeai.whatsapp"):
        response = post_meta(_meta_payload(
            _meta_message("Meu pedido está atrasado e ainda não chegou")))
    assert response.status_code == 200
    assert response.json() == {"status": "received"}
    assert len(sent) == 1

    logged = " ".join(record.getMessage() for record in caplog.records)
    assert "Processando mensagem: wamid=wamid.HBgMTESTE1 de=55629****6811" in logged
    assert "Resposta enfileirada: reply_id=" in logged
    assert "enviado=True" in logged
    # Número completo e texto da mensagem nunca vão para o log.
    assert SENDER_NUMBER not in logged
    assert "Meu pedido está atrasado" not in logged
