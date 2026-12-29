"""E7. SQLite real por caso, eventos assinados e transporte fictício."""
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier, Event

import httpx
import pytest
from fastapi.testclient import TestClient

from app import whatsapp
from app.handover import HandoverStore, get_store
from app.main import app
from app.outbox import LEASE_SECONDS

NUMBER = "0000000000000"
CLIENT = "loja-ficticia"
INSTANCE = "teste-local"
FAQ = "Preciso da segunda via da fatura"


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    monkeypatch.setenv("ATENDEAI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("ATENDEAI_SEGMENT", "provedor")
    monkeypatch.setenv("ATENDEAI_CLIENT_CONFIG", str(tmp_path / "cliente-ficticio.json"))
    monkeypatch.setattr(whatsapp, "EVOLUTION_INSTANCE", INSTANCE)
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda *_: pytest.fail("transporte real bloqueado"))


def event(kind):
    message = {"conversation": FAQ} if kind == "texto" else {kind: {"mimetype": "teste"}}
    key = {"id": "E7-" + kind, "remoteJid": NUMBER + "@s.whatsapp.net", "fromMe": False}
    return {"instance": INSTANCE, "event": "messages.upsert", "data": {"key": key, "message": message}}


def state(store):
    with store._connect() as db:
        queue = db.execute("SELECT * FROM whatsapp_outbox ORDER BY reply_id").fetchall()
        attempts = db.execute("SELECT * FROM whatsapp_attempts ORDER BY reply_id, attempt").fetchall()
    return [dict(r) for r in queue], [dict(r) for r in attempts]


def enqueue(store, mid="evento"):
    return store.record_exchange(customer_number=NUMBER, text=FAQ, reply="Resposta fixa", category="faq",
                                 protocol="", client_id=CLIENT, message_id=mid, instance=INSTANCE, now=datetime.now())


@pytest.mark.parametrize("kind", ["texto", "imageMessage", "audioMessage", "documentMessage"])
def test_e7_recupera_sem_reprocessar(kind, monkeypatch, post_whatsapp):
    packet = event(kind)
    sent, tried = [], []
    online = Event()
    delivered = Event()

    def transport(number, reply):
        tried.append((number, reply))
        if not online.is_set():
            raise ConnectionError("detalhe confidencial do transporte")
        sent.append((number, reply))
        delivered.set()
        return True

    monkeypatch.setattr(whatsapp, "send_whatsapp_message", transport)
    # Sem iniciar o monitor no primeiro cliente, para observar a primeira falha.
    api = TestClient(app)
    assert post_whatsapp(api, packet).json()["status"] == "received"
    assert post_whatsapp(api, packet).json() == {"status": "ignored", "reason": "duplicate"}
    store = get_store()
    queue, log = state(store)
    assert len(queue) == len(log) == len(tried) == 1
    assert queue[0]["state"] == "pending" and queue[0]["sent_at"] is None
    assert log[0]["error_type"] == "ConnectionError" and "confidencial" not in str(log)
    before = store.list_messages(NUMBER), store.list_tickets()
    assert [m["direction"] for m in before[0]] == ["in", "out"]
    assert before[1][1] == (0 if kind == "texto" else 1)
    if kind != "texto":
        assert before[1][0][0]["protocol"] in tried[0][1]

    whatsapp.reset_state()
    online.set()
    with TestClient(app) as api:
        assert delivered.wait(10), "monitor não recuperou a pendência automaticamente"
    # O encerramento do lifespan espera a baixa da tentativa em curso.
    store = get_store()
    assert sent == [tried[0]] == [(NUMBER, before[0][1]["text"])]
    queue, log = state(store)
    assert [a["outcome"] for a in log] == ["failed", "sent"]
    assert all(a["finished_at"] >= a["started_at"] for a in log)
    assert queue[0]["state"] == "sent" and queue[0]["due_at"] is None
    assert queue[0]["sent_at"] == log[-1]["finished_at"]
    with TestClient(app) as api:
        assert post_whatsapp(api, packet).json() == {"status": "ignored", "reason": "duplicate"}
    assert (store.list_messages(NUMBER), store.list_tickets()) == before
    assert len(tried) == 2 and state(store) == (queue, log)


def test_disputa_entre_conexoes_so_envia_uma_vez():
    store = get_store()
    enqueue(store)
    stores = [HandoverStore(store.db_path) for _ in range(6)]
    barrier = Barrier(len(stores))
    sent = []

    def compete(s):
        barrier.wait(timeout=20)
        return s.outbox.send_one(CLIENT, INSTANCE, lambda n, t: sent.append(t) or True)

    with ThreadPoolExecutor(max_workers=len(stores)) as pool:
        assert sum(pool.map(compete, stores)) == 1
    assert sent == ["Resposta fixa"]
    assert [r["outcome"] for r in state(store)[1]] == ["sent"]


@pytest.mark.parametrize("status_code", [401, 403])
def test_outbox_guarda_status_http_no_error_type(status_code):
    store = get_store()
    enqueue(store)

    def transport(number, reply):
        raise httpx.HTTPStatusError(
            f"{status_code} error",
            request=httpx.Request("POST", "https://graph.facebook.com/v27.0/123/messages"),
            response=httpx.Response(status_code, json={"error": {"code": 190}}),
        )

    assert store.outbox.send_one(CLIENT, INSTANCE, transport) is True
    _, log = state(store)
    assert log[0]["outcome"] == "failed"
    assert log[0]["error_type"] == f"HTTPStatusError:{status_code}"


def test_erro_permanente_400_descartado_apos_tres_tentativas(monkeypatch, caplog):
    store = get_store()
    enqueue(store)
    clock = time.time()
    monkeypatch.setattr("app.outbox.time.time", lambda: clock)

    def transport(number, reply):
        raise httpx.HTTPStatusError(
            "400 error",
            request=httpx.Request("POST", "https://graph.facebook.com/v27.0/123/messages"),
            response=httpx.Response(400, json={"error": {"code": 131030}}),
        )

    for expected_delay in (1, 2):
        assert store.outbox.send_one(CLIENT, INSTANCE, transport)
        queue, log = state(store)
        assert queue[0]["state"] == "pending" and queue[0]["due_at"] == clock + expected_delay
        assert queue[0]["failed_at"] is None
        assert log[-1]["error_type"] == "HTTPStatusError:400"
        clock += expected_delay
    # 3ª tentativa: erro permanente atingiu o teto — descarta, não reagenda.
    assert store.outbox.send_one(CLIENT, INSTANCE, transport)
    queue, log = state(store)
    assert queue[0]["state"] == "pending" and queue[0]["due_at"] is None
    assert queue[0]["failed_at"] == clock
    assert log[-1]["error_type"] == "HTTPStatusError:400"
    assert len(log) == 3
    assert "Descartado como erro permanente" in caplog.text
    # Mesmo muito depois, a linha descartada nunca volta a ser pega.
    clock += 10_000
    assert store.outbox.claim(CLIENT, INSTANCE) is None
    assert store.outbox.send_one(CLIENT, INSTANCE, transport) is False


@pytest.mark.parametrize("kind", ["http500", "connection"])
def test_erro_transitorio_reenviado_ate_dez_tentativas(monkeypatch, caplog, kind):
    store = get_store()
    enqueue(store)
    clock = time.time()
    monkeypatch.setattr("app.outbox.time.time", lambda: clock)

    def transport_500(number, reply):
        raise httpx.HTTPStatusError(
            "500 error",
            request=httpx.Request("POST", "https://graph.facebook.com/v27.0/123/messages"),
            response=httpx.Response(500, json={"error": {"code": 1}}),
        )

    def transport_connection(number, reply):
        raise ConnectionError("queda do transporte")

    transport = transport_500 if kind == "http500" else transport_connection
    expected_error = "HTTPStatusError:500" if kind == "http500" else "ConnectionError"
    for expected_delay in (1, 2, 4, 8, 16, 32, 60, 60, 60):
        assert store.outbox.send_one(CLIENT, INSTANCE, transport)
        queue, log = state(store)
        assert queue[0]["state"] == "pending" and queue[0]["due_at"] == clock + expected_delay
        assert queue[0]["failed_at"] is None
        assert log[-1]["error_type"] == expected_error
        clock += expected_delay
    # 10ª tentativa: transitório atingiu o teto — descarta, não reagenda.
    assert store.outbox.send_one(CLIENT, INSTANCE, transport)
    queue, log = state(store)
    assert queue[0]["state"] == "pending" and queue[0]["due_at"] is None
    assert queue[0]["failed_at"] == clock
    assert len(log) == 10
    assert "Descartado após 10 tentativas" in caplog.text
    clock += 10_000
    assert store.outbox.claim(CLIENT, INSTANCE) is None
    assert store.outbox.send_one(CLIENT, INSTANCE, transport) is False


def test_recupera_reserva_interrompida_e_recusa_baixa_atrasada(monkeypatch):
    store = get_store()
    enqueue(store)
    clock = time.time()
    monkeypatch.setattr("app.outbox.time.time", lambda: clock)
    job = store.outbox.claim(CLIENT, INSTANCE)
    other = HandoverStore(store.db_path).outbox
    assert other.claim(CLIENT, INSTANCE) is None
    clock += LEASE_SECONDS + 1
    recovered = other.claim(CLIENT, INSTANCE)
    assert recovered.text == job.text and recovered.attempt == 2
    assert not store.outbox.finish(job)
    assert other.finish(recovered)
    assert [r["outcome"] for r in state(store)[1]] == ["interrupted", "sent"]


def test_sem_confirmacao_reagenda_com_espera_limitada(monkeypatch):
    store = get_store()
    enqueue(store)
    clock = time.time()
    monkeypatch.setattr("app.outbox.time.time", lambda: clock)
    for delay in (1, 2, 4, 8, 16, 32, 60, 60):
        assert store.outbox.send_one(CLIENT, INSTANCE, lambda *_: False)
        queue, log = state(store)
        assert queue[0]["state"] == "pending" and queue[0]["due_at"] == clock + delay
        assert log[-1]["error_type"] == "NotConfirmed"
        assert store.outbox.claim(CLIENT, INSTANCE) is None
        clock += delay
    assert store.outbox.send_one(CLIENT, INSTANCE, lambda *_: True)
    assert len(state(store)[1]) == 9


def test_duplicata_na_fila_e_isolamento_de_cliente_e_instancia():
    store = get_store()
    assert enqueue(store) is not None and enqueue(store) is None
    assert store.outbox.claim("outro-cliente", INSTANCE) is None
    assert store.outbox.claim(CLIENT, "outra-instancia") is None
    assert store.outbox.send_one(CLIENT, INSTANCE, lambda *_: True)
    assert enqueue(store) is None
    assert len(store.list_messages(NUMBER)) == 2 and len(state(store)[1]) == 1


def test_transacao_nao_deixa_historico_sem_pendencia(monkeypatch):
    store = get_store()

    def fail(*args):
        raise sqlite3.OperationalError("disco indisponível")

    monkeypatch.setattr(store.outbox, "enqueue", fail)
    with pytest.raises(sqlite3.OperationalError):
        enqueue(store)
    assert store.list_messages(NUMBER) == []
    assert state(store) == ([], [])


def test_migracao_nao_reenvia_respostas_antigas():
    store = get_store()
    whatsapp.compose_reply(NUMBER, FAQ, message_id="LOCAL")
    with store._connect() as db:
        db.executescript("DROP TABLE whatsapp_attempts; DROP TABLE whatsapp_outbox;")
    migrated = HandoverStore(store.db_path)
    assert len(migrated.list_messages(NUMBER)) == 2
    assert state(migrated) == ([], [])
    assert enqueue(migrated) is not None
