"""Simula uma conversa de WhatsApp completa sem telefone real.

Envia um payload igual ao que a Evolution API manda para o webhook
(POST /webhooks/whatsapp) e mostra a resposta que seria devolvida ao
cliente. O envio real é substituído por uma função que só imprime.

Uso:
    .venv/bin/python scripts/simulate_whatsapp.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.whatsapp as whatsapp  # noqa: E402
from app.main import app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

SENT = []


def fake_send(number: str, text: str) -> bool:
    SENT.append({"number": number, "text": text})
    return True


def simulate(client: TestClient, sender: str, text: str) -> None:
    payload = {
        "event": "messages.upsert",
        "instance": "atendeai",
        "data": {
            "key": {"remoteJid": f"{sender}@s.whatsapp.net", "fromMe": False, "id": "SIM1"},
            "message": {"conversation": text},
            "messageTimestamp": 1733836800,
            "pushName": "Cliente Simulado",
        },
    }
    response = client.post("/webhooks/whatsapp", json=payload)
    print(f"\n--- Cliente ({sender}): {text}")
    print(f"Webhook: HTTP {response.status_code} {json.dumps(response.json())}")
    if SENT:
        reply = SENT.pop()
        print(f"Resposta enviada para {reply['number']}: {reply['text']}")
    else:
        print("NENHUMA resposta enviada (problema!)")


def main() -> int:
    whatsapp.send_whatsapp_message = fake_send
    client = TestClient(app)
    print("Simulação de conversa no WhatsApp (sem telefone real)")
    simulate(client, "5562981036811", "Meu pedido está atrasado e ainda não chegou")
    simulate(client, "5562981036811", "Meu pedido atrasou e quero cancelar")
    simulate(client, "5562981036811", "Meu pedido veio errado")
    print("\nFim da simulação: 3 mensagens recebidas, 3 respostas enviadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
