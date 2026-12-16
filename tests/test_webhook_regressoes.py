"""Regressões da rodada ATD-20261215-2137. Somente o transporte é simulado."""
import hmac
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app import whatsapp
from app.handover import get_store
from app.main import app

URL = "/webhooks/whatsapp"
NUMBER = "0000000000000"
DISPUTE = "Quero contestar essa cobrança"
FAQ = "Preciso da segunda via da fatura"
PRINTER = "Minha impressora está offline"


def event(mid, text=DISPUTE):
    return {
        "event": "messages.upsert",
        "instance": "teste-local",
        "data": {
            "key": {"id": mid, "remoteJid": NUMBER + "@s.whatsapp.net", "fromMe": False},
            "message": {"conversation": text},
        },
    }


@pytest.fixture
def channel(monkeypatch, tmp_path):
    monkeypatch.setenv("ATENDEAI_SEGMENT", "provedor")
    monkeypatch.setenv("ATENDEAI_CLIENT_ID", "teste")
    monkeypatch.setenv("ATENDEAI_CLIENT_CONFIG", str(tmp_path / "sem-config.json"))
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)
    with TestClient(app) as client:
        yield client, sent


def effects(sent):
    store = get_store()
    return store.list_tickets(), store.list_messages(NUMBER), list(sent)


@pytest.mark.parametrize("case,code", [
    ("S1", 401), ("S2", 403), ("S9", 403), ("S10A", 503), ("S10B", 503),
    ("espacos", 503), ("duplicado", 401),
])
def test_recusa_sem_efeitos(channel, monkeypatch, case, code):
    client, sent = channel
    secret = "segredo-ficticio"
    monkeypatch.setenv("ATENDEAI_WEBHOOK_SECRET", secret)
    if case == "S10A":
        monkeypatch.delenv("ATENDEAI_WEBHOOK_SECRET")
    elif case in ("S10B", "espacos"):
        secret = "" if case == "S10B" else "   "
        monkeypatch.setenv("ATENDEAI_WEBHOOK_SECRET", secret)
    body = json.dumps(event(case), ensure_ascii=False).encode()
    key = b"outra-chave" if case == "S2" else secret.encode()
    signature = "sha256=" + hmac.new(key, body, "sha256").hexdigest()
    if case == "S9":
        body += b" "  # Mesmo JSON, bytes diferentes.
    headers = [("Content-Type", "application/json")]
    if case != "S1":
        headers.append(("X-Hub-Signature-256", signature))
    if case == "duplicado":
        headers.append(headers[-1])
    assert client.post(URL, content=body, headers=headers).status_code == code
    assert effects(sent) == (([], 0), [], [])
    with closing(sqlite3.connect(get_store().db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM webhook_deliveries").fetchone() == (0,)


@pytest.mark.parametrize("mid", [None, "", "  "])
def test_mensagem_sem_id_nao_dispara_tarefa(channel, post_whatsapp, mid):
    client, sent = channel
    assert post_whatsapp(client, event(mid)).status_code == 400
    assert effects(sent) == (([], 0), [], [])


def test_s3_e_dup2(channel, post_whatsapp):
    client, sent = channel
    payload = event("S3")
    assert post_whatsapp(client, payload).json() == {"status": "received"}
    before = effects(sent)
    (tickets, total), history, replies = before
    assert total == len(replies) == 1
    assert tickets[0]["protocol"] in replies[0][1]
    assert [m["direction"] for m in history] == ["in", "out"]
    whatsapp.reset_state()
    assert post_whatsapp(client, payload).json() == {"status": "ignored", "reason": "duplicate"}
    assert effects(sent) == before


def test_w5_abertura_e_resposta_ativa(channel, post_whatsapp, monkeypatch):
    client, sent = channel
    monkeypatch.setenv("ATENDEAI_SEGMENT", "suporte_tecnico")
    for i, payload in enumerate([event("W5", PRINTER), event("W5ATIVO", "Não aparece")], start=1):
        assert post_whatsapp(client, payload).json() == {"status": "received"}
        before = effects(sent)
        (tickets, total), history, replies = before
        assert total == 1 and len(replies) == i and len(history) == 2 * i
        questions = json.loads(tickets[0]["perguntas_respostas"])
        assert questions and questions[0]["pergunta"]
        answers = [q["resposta"] for q in questions if q["resposta"] is not None]
        assert answers == ([] if i == 1 else ["Não aparece"])
        for _ in range(2):
            assert post_whatsapp(client, payload).json()["reason"] == "duplicate"
            assert effects(sent) == before


def test_concorrencia_mesmo_id(channel, post_whatsapp):
    client, sent = channel
    ready = Barrier(8)

    def deliver(_):
        ready.wait(timeout=15)
        return post_whatsapp(client, event("SIMULTANEO")).json()

    with ThreadPoolExecutor(max_workers=ready.parties) as pool:
        results = list(pool.map(deliver, range(ready.parties)))
    assert results.count({"status": "received"}) == 1
    assert results.count({"status": "ignored", "reason": "duplicate"}) == 7
    (_, total), history, replies = effects(sent)
    assert total == len(replies) == 1 and len(history) == 2


@pytest.mark.parametrize("hour", [10, 21], ids=["FAQ10", "FAQ21"])
def test_faq_sem_chamado(channel, post_whatsapp, monkeypatch, hour):
    client, sent = channel

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 15, hour, tzinfo=tz)

    monkeypatch.setattr(whatsapp, "datetime", Clock)
    payload = event(f"FAQ{hour}", FAQ)
    assert post_whatsapp(client, payload).json() == {"status": "received"}
    (_, total), history, replies = effects(sent)
    assert total == 0 and len(history) == 2 and len(replies) == 1
    faq = Path(__file__).resolve().parents[1] / "data" / "faq.json"
    answer = next(row["answer"] for row in json.loads(faq.read_text(encoding="utf-8-sig"))
                  if row["question"] == "Como pedir a segunda via da fatura?")
    reply = replies[0][1]
    assert answer in reply
    assert "seu chamado já ficou registrado" not in reply.lower()
    if hour == 21:
        assert reply == answer
    else:
        assert "nome completo" in reply
    whatsapp.reset_state()
    assert post_whatsapp(client, payload).json()["reason"] == "duplicate"
    assert effects(sent) == (([], 0), history, replies)


def test_midia_em_duplicata(channel, post_whatsapp):
    client, sent = channel
    payload = event("MIDIA")
    payload["data"]["message"] = {"audioMessage": {}}
    assert post_whatsapp(client, payload).json()["media"] is True
    assert post_whatsapp(client, payload).json()["reason"] == "duplicate"
    (tickets, total), history, replies = effects(sent)
    assert total == len(replies) == 1 and len(history) == 2
    assert tickets[0]["category"] == "midia"


def test_mesmo_id_em_clientes_diferentes(channel, post_whatsapp, monkeypatch):
    client, sent = channel
    for tenant in ("loja-a", "loja-b"):
        monkeypatch.setenv("ATENDEAI_CLIENT_ID", tenant)
        assert post_whatsapp(client, event("M1")).json()["status"] == "received"
        assert post_whatsapp(client, event("M1")).json()["reason"] == "duplicate"
    (tickets, total), history, replies = effects(sent)
    assert total == len(replies) == 2 and len(history) == 4
    assert {t["client_id"] for t in tickets} == {"loja-a", "loja-b"}


def test_erro_na_reserva_permite_nova_entrega(channel, post_whatsapp, monkeypatch):
    client, sent = channel

    def unavailable(*args):
        raise sqlite3.OperationalError("banco indisponível")

    with monkeypatch.context() as context:
        context.setattr(get_store(), "claim_delivery", unavailable)
        assert post_whatsapp(client, event("BANCO")).status_code == 503
        assert effects(sent) == (([], 0), [], [])
    assert post_whatsapp(client, event("BANCO")).json() == {"status": "received"}
    assert len(sent) == 1


def test_id_anterior_a_migracao(channel, post_whatsapp):
    client, sent = channel
    get_store().create_ticket(customer_number=NUMBER, category="contestacao_cobranca",
                              message=DISPUTE, message_id="ANTIGO", client_id="teste")
    before = effects(sent)
    assert post_whatsapp(client, event("ANTIGO")).json()["reason"] == "duplicate"
    assert effects(sent) == before


def test_falha_de_abertura_nao_confirma_chamado(channel, monkeypatch):
    config = whatsapp.load_client_config()
    config["texts"]["off_hours"] = "Seu chamado já ficou registrado."

    def fail(**kwargs):
        raise sqlite3.OperationalError("sem acesso ao banco")

    monkeypatch.setattr(get_store(), "create_ticket", fail)
    reply = whatsapp.compose_reply(NUMBER, DISPUTE, config=config, now=datetime(2026, 12, 15, 21))
    assert "Não consegui registrar" in reply
    assert "Seu chamado já ficou registrado" not in reply
    assert get_store().list_tickets()[1] == 0


def test_recusa_nao_consome_id(channel, post_whatsapp):
    client, sent = channel
    payload = event("CORRIGIDO")
    assert client.post(URL, json=payload).status_code == 401
    assert post_whatsapp(client, payload).json() == {"status": "received"}
    assert len(sent) == 1


def test_reserva_libera_banco_apos_transacao():
    store = get_store()
    assert store.claim_delivery("teste", "FECHAR")
    with store._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM webhook_deliveries").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
