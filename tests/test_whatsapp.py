"""Testes do webhook de WhatsApp (Evolution API).

O envio real é substituído por um fake: nenhum teste chama a Evolution API
nem o WhatsApp de verdade. O TestClient executa as BackgroundTasks antes de
devolver a resposta, então dá para afirmar o que foi enviado.
"""
import app.whatsapp as whatsapp
from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)

INSTANCE_NUMBER = "5562981036811"


def _payload(text=None, **overrides):
    message = {"conversation": text} if text is not None else {"stickerMessage": {}}
    data = {
        "key": {"remoteJid": f"{INSTANCE_NUMBER}@s.whatsapp.net", "fromMe": False, "id": "MSG1"},
        "message": message,
        "messageTimestamp": 1733836800,
        "pushName": "Cliente Teste",
    }
    data.update(overrides)
    return {"event": "messages.upsert", "instance": "atendeai", "data": data}


def test_webhook_responde_e_envia_resposta(monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)

    response = client.post("/webhooks/whatsapp", json=_payload("Meu pedido está atrasado e ainda não chegou"))
    assert response.status_code == 200
    assert response.json() == {"status": "received"}

    assert len(sent) == 1
    number, text = sent[0]
    assert number == INSTANCE_NUMBER
    assert "acompanhar o status do pedido" in text


def test_webhook_ignora_mensagens_proprias(monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)

    payload = _payload("Meu pedido está atrasado")
    payload["data"]["key"]["fromMe"] = True
    response = client.post("/webhooks/whatsapp", json=payload)
    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert sent == []


def test_webhook_ignora_eventos_que_nao_sao_mensagem(monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)

    response = client.post("/webhooks/whatsapp", json={"event": "connection.update", "data": {}})
    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert sent == []


def test_webhook_ignora_mensagem_sem_texto(monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)

    response = client.post("/webhooks/whatsapp", json=_payload())
    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert sent == []


def test_webhook_ignora_grupos(monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)

    payload = _payload("Meu pedido está atrasado")
    payload["data"]["key"]["remoteJid"] = "120363012345678@g.us"
    response = client.post("/webhooks/whatsapp", json=payload)
    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert sent == []


def test_webhook_le_texto_estendido(monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)

    payload = _payload()
    payload["data"]["message"] = {"extendedTextMessage": {"text": "Quero cancelar meu pedido"}}
    response = client.post("/webhooks/whatsapp", json=payload)
    assert response.status_code == 200
    assert response.json() == {"status": "received"}
    assert len(sent) == 1
    assert "cancelamento" in sent[0][1]


def test_webhook_status():
    response = client.get("/webhooks/whatsapp")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["provider"] == "evolution"


def test_send_whatsapp_message_chama_evolution(monkeypatch):
    calls = []

    class FakeResponse:
        status_code = 201

        def raise_for_status(self):
            return None

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "headers": headers, "json": json})
        return FakeResponse()

    monkeypatch.setattr(whatsapp.httpx, "post", fake_post)
    monkeypatch.setattr(whatsapp, "EVOLUTION_API_URL", "http://localhost:8080")
    monkeypatch.setattr(whatsapp, "EVOLUTION_API_KEY", "chave-teste")
    monkeypatch.setattr(whatsapp, "EVOLUTION_INSTANCE", "atendeai")

    assert whatsapp.send_whatsapp_message(INSTANCE_NUMBER, "Olá!") is True
    assert len(calls) == 1
    assert calls[0]["url"] == "http://localhost:8080/message/sendText/atendeai"
    assert calls[0]["headers"]["apikey"] == "chave-teste"
    assert calls[0]["json"] == {"number": INSTANCE_NUMBER, "text": "Olá!"}


def test_process_incoming_message_envia_resposta_do_orquestrador(monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)

    whatsapp.process_incoming_message(INSTANCE_NUMBER, "Meu pedido veio errado")
    assert len(sent) == 1
    assert sent[0][0] == INSTANCE_NUMBER
    assert "pedido" in sent[0][1].lower()
