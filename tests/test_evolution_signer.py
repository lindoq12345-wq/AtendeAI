"""E6 e S4. Só eventos fictícios, API real em memória e SQLite temporário."""
import hmac
import json
import logging
import secrets

import httpx
import pytest
from fastapi.testclient import TestClient

from app import evolution_signer as signer, whatsapp
from app.handover import get_store
from app.main import app

ORIGIN = "/events/evolution"
RECEIVER = "/webhooks/whatsapp"
INSTANCE = "e6-local"
NUMBER = "0000000000000"


def event(**changes):
    packet = {
        "instance": INSTANCE,
        "event": "messages.upsert",
        "data": {
            "key": {"id": "evento-e6", "remoteJid": NUMBER + "@s.whatsapp.net", "fromMe": False},
            "message": {"conversation": "Quero contestar essa cobrança"},
        },
    }
    # O espaçamento, a quebra de linha e o UTF-8 fazem parte do HMAC.
    return (json.dumps({**packet, **changes}, ensure_ascii=False, indent=2) + "\r\n").encode()


@pytest.fixture
def keys(monkeypatch, tmp_path):
    token, secret = secrets.token_hex(32), secrets.token_hex(32)
    monkeypatch.setenv("EVOLUTION_WEBHOOK_TOKEN", token)
    monkeypatch.setenv("ATENDEAI_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("EVOLUTION_INSTANCE", INSTANCE)
    monkeypatch.setenv("ATENDEAI_CLIENT_ID", "e6-teste")
    monkeypatch.setenv("ATENDEAI_CLIENT_CONFIG", str(tmp_path / "sem-cliente.json"))
    monkeypatch.setenv("ATENDEAI_SEGMENT", "provedor")
    monkeypatch.setattr(whatsapp, "EVOLUTION_INSTANCE", INSTANCE)
    return token, secret


@pytest.fixture
def sent(monkeypatch):
    replies = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda n, t: replies.append((n, t)) or True)
    return replies


def check_no_effects(sent):
    assert sent == []
    tables = ("webhook_deliveries", "tickets", "messages", "whatsapp_outbox", "whatsapp_attempts")
    with get_store()._connect() as conn:
        for table in tables:
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


def headers(token):
    return {"Content-Type": "application/json; charset=utf-8", "Authorization": "Bearer " + token}


def blocked(_request):
    pytest.fail("O assinador não deveria ter encaminhado esta entrega")


def test_hmac_sha256_rfc4231_caso_1():
    # https://www.rfc-editor.org/rfc/rfc4231#section-4.2
    assert signer.signature(b"Hi There", "\x0b" * 20) == (
        "sha256=b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
    )


def test_e6_entrega_exata_e_reentrega_sem_duplicar(keys, sent, caplog):
    token, secret = keys
    body = event()
    signed = "sha256=" + hmac.new(secret.encode(), body, "sha256").hexdigest()
    received = []
    caplog.set_level(logging.DEBUG)

    async def forward(req):
        assert str(req.url) == signer.WEBHOOK
        assert req.content == body
        assert req.headers.get_list("x-hub-signature-256") == [signed]
        assert "authorization" not in req.headers and "apikey" not in req.headers
        response = await httpx.ASGITransport(app=app).handle_async_request(req)
        await response.aread()
        received.append(response.json())
        return response

    incoming = {**headers(token), "X-Hub-Signature-256": "nao-repassar", "apikey": token}
    with TestClient(signer.create_app(transport=httpx.MockTransport(forward))) as client:
        for _ in range(2):
            response = client.post(ORIGIN, content=body, headers=incoming)
            assert response.status_code == 200
            assert response.content == b"" and "x-hub-signature-256" not in response.headers
    assert received == [{"status": "received"}, {"status": "ignored", "reason": "duplicate"}]
    assert len(sent) == 1 and sent[0][0] == NUMBER
    assert [m["direction"] for m in get_store().list_messages(NUMBER)] == ["in", "out"]
    assert all(value not in caplog.text for value in (secret, token, signed))


@pytest.mark.parametrize("case,status", [
    ("anonimo", 401), ("token_errado", 403), ("duplicado", 401), ("outra_instancia", 403),
    ("outro_evento", 400), ("sem_id", 400), ("json_invalido", 400), ("limite", 413), ("comprimido", 415),
])
def test_e6_recusa_antes_de_assinar(keys, sent, case, status):
    token, _ = keys
    incoming = list(headers(token).items())
    body = event()
    if case == "anonimo":
        incoming.pop()
    elif case == "token_errado":
        incoming = list(headers("token-ficticio-errado").items())
    elif case == "duplicado":
        incoming.append(incoming[-1])
    elif case == "outra_instancia":
        body = event(instance="outra")
    elif case == "outro_evento":
        body = event(event="connection.update")
    elif case == "sem_id":
        body = event(data={"key": {}, "message": {"conversation": "teste"}})
    elif case == "json_invalido":
        body = b"{"
    elif case == "limite":
        body += b" " * signer.MAX_BODY
    elif case == "comprimido":
        incoming.append(("Content-Encoding", "gzip"))
    with TestClient(signer.create_app(transport=httpx.MockTransport(blocked))) as client:
        assert client.post(ORIGIN, content=body, headers=incoming).status_code == status
    check_no_effects(sent)


@pytest.mark.parametrize("case", ["sem_token", "sem_hmac", "em_branco", "sem_instancia", "mesma_chave"])
def test_s4_configuracao_incompleta_fecha_entrada(keys, monkeypatch, sent, case):
    token, _ = keys
    if case == "sem_token":
        monkeypatch.delenv("EVOLUTION_WEBHOOK_TOKEN")
    elif case == "sem_hmac":
        monkeypatch.delenv("ATENDEAI_WEBHOOK_SECRET")
    elif case == "em_branco":
        monkeypatch.setenv("ATENDEAI_WEBHOOK_SECRET", "   ")
    elif case == "sem_instancia":
        monkeypatch.delenv("EVOLUTION_INSTANCE")
    elif case == "mesma_chave":
        monkeypatch.setenv("ATENDEAI_WEBHOOK_SECRET", token)
    with TestClient(signer.create_app(transport=httpx.MockTransport(blocked))) as client:
        assert client.post(ORIGIN, content=event(), headers=headers(token)).status_code == 503
        assert client.post(ORIGIN, content=event()).status_code == 503
    check_no_effects(sent)


@pytest.mark.parametrize("case,status", [("sem_assinatura", 401), ("corpo_alterado", 403)])
def test_s4_receptor_recusa_sem_efeito(keys, sent, case, status, caplog):
    token, secret = keys
    body = event()
    incoming = headers(token)  # Credencial de origem não autoriza acesso direto.
    if case == "corpo_alterado":
        incoming["X-Hub-Signature-256"] = signer.signature(body, secret)
        body += b" "
    with TestClient(app) as client:
        assert client.post(RECEIVER, content=body, headers=incoming).status_code == status
        check_no_effects(sent)
    assert all(value not in caplog.text for value in keys)


@pytest.mark.parametrize("case,status", [("timeout", 502), ("redirecionamento", 502), ("indisponivel", 503)])
def test_e6_falha_do_destino_sem_vazar_segredos(keys, case, status, caplog):
    token, secret = keys
    caplog.set_level(logging.DEBUG)
    calls = []

    def fail(req):
        calls.append(str(req.url))
        if case == "timeout":
            raise httpx.ReadTimeout(secret, request=req)
        if case == "redirecionamento":
            return httpx.Response(307, headers={"Location": "https://example.invalid/"})
        return httpx.Response(503, text=secret, headers={"X-Detalhe": token})

    with TestClient(signer.create_app(transport=httpx.MockTransport(fail))) as client:
        response = client.post(ORIGIN, content=event(), headers=headers(token))
    assert response.status_code == status and calls == [signer.WEBHOOK]
    assert all(value not in caplog.text + response.text + str(response.headers) for value in keys)


def test_destino_explicito_no_create_app(keys):
    token, _ = keys
    dest = "https://api-exemplo.invalid/webhooks/whatsapp"
    seen = []

    async def forward(req):
        seen.append(str(req.url))
        return httpx.Response(200, json={"status": "received"})

    app = signer.create_app(transport=httpx.MockTransport(forward), destination=dest)
    with TestClient(app) as client:
        response = client.post(ORIGIN, content=event(), headers=headers(token))
    assert response.status_code == 200
    assert seen == [dest]


def test_destino_padrao_le_atenadeai_webhook_url(monkeypatch):
    import importlib

    url = "https://atendeai-wzp1.onrender.com/webhooks/whatsapp"
    monkeypatch.setenv("ATENDEAI_WEBHOOK_URL", url)
    importlib.reload(signer)
    try:
        assert signer.WEBHOOK == url
    finally:
        monkeypatch.delenv("ATENDEAI_WEBHOOK_URL")
        importlib.reload(signer)
    assert signer.WEBHOOK == "http://atendeai-api:8000/webhooks/whatsapp"
