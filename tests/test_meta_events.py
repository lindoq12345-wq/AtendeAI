"""Exercita o webhook local com assinaturas e respostas da Meta simuladas."""
import json
import logging
import secrets

import httpx
import pytest
from fastapi.testclient import TestClient

from app import meta
from app.handover import get_store
from app.main import app
from app.meta_events import ref, trace
from app.outbox import current_reply_id

PATH = "/webhooks/whatsapp"
PHONE = "550080000000"  # DDD 00, fictício
BODY = "Quero a segunda via da minha fatura"


@pytest.fixture
def scenario(monkeypatch, caplog):
    secret = secrets.token_hex(32)
    monkeypatch.setenv("WHATSAPP_PROVIDER", "meta")
    monkeypatch.setenv("ATENDEAI_SEGMENT", "provedor")
    monkeypatch.setenv("META_APP_SECRET", secret)
    monkeypatch.setenv("META_PHONE_NUMBER_ID", "test-phone")
    monkeypatch.setenv("META_ACCESS_TOKEN", "token-simulado")
    caplog.set_level(logging.INFO, logger=trace.name)
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs["json"])
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"messages": [{"id": f"wamid.out.{len(calls)}"}]})

    monkeypatch.setattr(meta.httpx, "post", fake_post)
    client = TestClient(app)

    def submit(value, *, signed=True):
        body = json.dumps({"object": "whatsapp_business_account", "entry": [
            {"changes": [{"field": "messages", "value": value}]}
        ]}).encode()
        signature = meta.meta_signature(body, secret if signed else "errada")
        return client.post(PATH, content=body, headers={
            "Content-Type": "application/json", "X-Hub-Signature-256": signature,
        })

    return submit, calls


def incoming(i):
    return {"from": PHONE, "id": f"wamid.in.{i}", "type": "text", "text": {"body": BODY}}


def test_quinze_mensagens_e_uma_reentrega(scenario, caplog):
    submit, calls = scenario
    for i in range(1, 16):
        assert submit({"messages": [incoming(i)]}).json() == {"status": "received"}
    assert submit({"messages": [incoming(15)]}).json()["reason"] == "duplicate"
    assert len(calls) == 15
    assert all(c["to"] == "5500980000000" and c["text"]["body"].strip() for c in calls)
    with get_store()._connect() as conn:
        rows = conn.execute("SELECT reply_id, message_id FROM whatsapp_outbox ORDER BY reply_id").fetchall()
    assert len(rows) == 15
    for n, row in enumerate(rows, 1):
        i, reply_id = ref(row["message_id"]), row["reply_id"]
        assert f"etapa=fila entrada={i} resposta={reply_id}" in caplog.text
        assert f"etapa=aceite http=200 resposta={reply_id} saida={ref(f'wamid.out.{n}')}" in caplog.text
    assert "etapa=duplicada" in caplog.text
    assert not any(p in caplog.text for p in (PHONE, "5500980000000", BODY, "token-simulado", "wamid."))
    assert current_reply_id.get() is None


@pytest.mark.parametrize("state", ["sent", "delivered", "read", "failed"])
def test_recibo_correlacionado_sem_resposta_extra(scenario, caplog, state):
    submit, calls = scenario
    submit({"messages": [incoming(1)]})
    outbound = "wamid.out.1"
    receipt = {"id": outbound, "status": state, "recipient_id": PHONE}
    if state == "failed":
        receipt["errors"] = [{"code": 131026, "message": "DETALHE PRIVADO"}]
    for _ in range(2):
        assert submit({"statuses": [receipt]}).status_code == 200
    assert len(calls) == 1
    assert f"recibo={state} saida={ref(outbound)}" in caplog.text
    assert ("code=131026" in caplog.text) == (state == "failed")
    assert not any(p in caplog.text for p in (PHONE, outbound, "DETALHE PRIVADO"))
    with get_store()._connect() as conn:
        assert conn.execute("SELECT count(*) FROM whatsapp_attempts").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM whatsapp_outbox WHERE due_at IS NOT NULL").fetchone()[0] == 0


def test_recibo_nao_autenticado_nao_gera_evidencia(scenario, caplog):
    submit, calls = scenario
    payload = {"statuses": [{"id": "wamid.invalido", "status": "delivered"}]}
    assert submit(payload, signed=False).status_code == 403
    assert "recibo=" not in caplog.text
    assert not calls


def test_lote_misto_nao_perde_entrada_nem_expoe_campos(scenario, caplog):
    submit, calls = scenario
    statuses = [None, {}, {"status": ["failed"]}, {"id": "X", "status": "FALSO"},
                {"id": "Y", "status": "failed", "errors": [{"code": "DADO PRIVADO"}]},
                {"id": "Z", "status": "delivered"}]
    assert submit({"messages": [incoming(1)], "statuses": statuses}).json()["status"] == "received"
    assert len(calls) == 1
    assert "recibo=failed" in caplog.text and "recibo=delivered" in caplog.text
    assert "FALSO" not in caplog.text and "DADO PRIVADO" not in caplog.text


def test_recusa_imediata_sem_texto_livre(scenario, monkeypatch, caplog):
    submit, _ = scenario

    def denied(url, **kwargs):
        return httpx.Response(400, request=httpx.Request("POST", url),
                              json={"error": {"code": 131030, "message": f"{PHONE} segredoteste"}})
    monkeypatch.setattr(meta.httpx, "post", denied)
    assert submit({"messages": [incoming(1)]}).status_code == 200
    assert "status=400 erro=code=131030 resposta=" in caplog.text
    assert "etapa=aceite" not in caplog.text
    assert "segredoteste" not in caplog.text and PHONE not in caplog.text
    assert current_reply_id.get() is None


@pytest.mark.parametrize("body", [b"", b"{}", b'{"messages":[null]}'])
def test_aceite_sem_id_nao_provoca_reenvio(scenario, monkeypatch, caplog, body):
    submit, _ = scenario

    def empty_reply(url, **kwargs):
        return httpx.Response(200, request=httpx.Request("POST", url), content=body)
    monkeypatch.setattr(meta.httpx, "post", empty_reply)
    submit({"messages": [incoming(1)]})
    assert "etapa=aceite http=200" in caplog.text and "saida=-" in caplog.text
    with get_store()._connect() as conn:
        assert conn.execute("SELECT due_at FROM whatsapp_outbox").fetchone()[0] is None
