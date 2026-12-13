"""Testes da persistência e da fila de transbordo (SQLite).

O que esta suíte prova (bloqueio 2, antes de vender):
- o protocolo é sequencial e nunca repete no mesmo dia;
- o protocolo e a fila sobrevivem a um reinício da API;
- GET /handover lista os tickets pendentes, com filtro por status.
"""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import whatsapp
from app.handover import HandoverStore
from app.main import app

client = TestClient(app)
DAY = datetime(2026, 12, 13, 10, 0)
NEXT_DAY = datetime(2026, 12, 14, 10, 0)


def test_protocolo_sequencial_e_sem_repetir(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    assert store.next_protocol(DAY) == "20261213-0001"
    assert store.next_protocol(DAY) == "20261213-0002"
    assert store.next_protocol(DAY) == "20261213-0003"


def test_protocolo_sobrevive_a_reinicio(tmp_path):
    """Simula o reinício da API: novo store no mesmo arquivo continua a sequência."""
    db = tmp_path / "fila.db"
    assert HandoverStore(db).next_protocol(DAY) == "20261213-0001"
    assert HandoverStore(db).next_protocol(DAY) == "20261213-0002"
    # "Reinício": outra instância, mesmo arquivo — não volta para 0001.
    assert HandoverStore(db).next_protocol(DAY) == "20261213-0003"
    assert HandoverStore(db).next_protocol(NEXT_DAY) == "20261214-0001"


def test_ticket_criado_e_listado_por_status(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = store.create_ticket(
        customer_number="5562999990001", category="fatura",
        message="Quero contestar a fatura", protocol="20261213-0001", now=DAY,
    )
    assert ticket["status"] == "pendente"
    assert ticket["customer_number"] == "5562999990001"

    store.create_ticket(
        customer_number="5562999990002", category="sinal",
        message="Internet caiu", protocol="20261213-0002", now=DAY,
    )
    assert len(store.list_tickets()) == 2
    assert len(store.list_tickets("pendente")) == 2

    store.update_status("20261213-0001", "em_atendimento", now=DAY)
    assert len(store.list_tickets("pendente")) == 1
    assert store.get_ticket("20261213-0001")["status"] == "em_atendimento"

    store.update_status("20261213-0001", "resolvido", now=DAY)
    resolved = store.get_ticket("20261213-0001")
    assert resolved["status"] == "resolvido"
    assert resolved["resolved_at"] is not None
    assert len(store.list_tickets("pendente")) == 1


def test_status_invalido_rejeitado(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    with pytest.raises(ValueError):
        store.list_tickets("sumiu")
    with pytest.raises(ValueError):
        store.update_status("20261213-0001", "sumiu")
    assert store.update_status("20261213-9999", "resolvido") is None


def test_historico_de_mensagens_por_numero(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    store.record_message(customer_number="5562999990001", direction="in",
                         text="Internet caiu", category="sinal", now=DAY)
    store.record_message(customer_number="5562999990001", direction="out",
                         text="Vou encaminhar para a equipe", category="sinal", now=DAY)
    store.record_message(customer_number="5562999990002", direction="in",
                         text="Outra pessoa", now=DAY)
    history = store.list_messages("5562999990001")
    assert [m["direction"] for m in history] == ["in", "out"]
    assert history[0]["text"] == "Internet caiu"


def _payload(text):
    return {
        "event": "messages.upsert",
        "instance": "atendeai",
        "data": {
            "key": {"remoteJid": "5562981036811@s.whatsapp.net", "fromMe": False, "id": "MSG1"},
            "message": {"conversation": text},
            "messageTimestamp": 1733836800,
            "pushName": "Cliente Teste",
        },
    }


def test_webhook_cria_ticket_visivel_no_handover(monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)

    response = client.post("/webhooks/whatsapp", json=_payload("Quero cancelar meu pedido"))
    assert response.status_code == 200
    assert len(sent) == 1
    assert "protocolo" in sent[0][1]

    listing = client.get("/handover")
    assert listing.status_code == 200
    assert listing.json()["count"] == 1
    ticket = listing.json()["tickets"][0]
    assert ticket["status"] == "pendente"
    assert ticket["customer_number"] == "5562981036811"
    assert ticket["message"] == "Quero cancelar meu pedido"

    pending = client.get("/handover", params={"status": "pendente"})
    assert pending.json()["count"] == 1
    resolved = client.get("/handover", params={"status": "resolvido"})
    assert resolved.json()["count"] == 0

    detail = client.get(f"/handover/{ticket['protocol']}")
    assert detail.status_code == 200
    assert detail.json()["ticket"]["protocol"] == ticket["protocol"]
    assert len(detail.json()["messages"]) == 2  # entrada + resposta


def test_handover_rejeita_status_invalido_e_ticket_inexistente():
    assert client.get("/handover", params={"status": "sumiu"}).status_code == 400
    assert client.get("/handover/20261213-9999").status_code == 404
