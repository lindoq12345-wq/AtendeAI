"""Simula uma conversa de WhatsApp completa sem telefone real.

Envia um payload igual ao que a Evolution API manda para o webhook
(POST /webhooks/whatsapp) e mostra a resposta que seria devolvida ao
cliente. O envio real é substituído por uma função que só imprime.

Uso:
    .venv/bin/python scripts/simulate_whatsapp.py
"""
import hmac
import json
import os
import secrets
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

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
            "key": {"remoteJid": f"{sender}@s.whatsapp.net", "fromMe": False, "id": uuid4().hex},
            "message": {"conversation": text},
            "messageTimestamp": 1733836800,
            "pushName": "Cliente Simulado",
        },
    }
    body = json.dumps(payload, ensure_ascii=False).encode()
    signature = hmac.digest(os.environ["ATENDEAI_WEBHOOK_SECRET"].encode(), body, "sha256").hex()
    response = client.post(
        "/webhooks/whatsapp", content=body,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={signature}"},
    )
    response.raise_for_status()
    print(f"\n--- Cliente ({sender}): {text}")
    print(f"Webhook: HTTP {response.status_code} {json.dumps(response.json())}")
    if SENT:
        reply = SENT.pop()
        print(f"Resposta enviada para {reply['number']}: {reply['text']}")
    else:
        raise RuntimeError("Nenhuma resposta gerada na simulação")


def main() -> int:
    whatsapp.send_whatsapp_message = fake_send
    os.environ["ATENDEAI_WEBHOOK_SECRET"] = secrets.token_hex(32)
    for key in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        os.environ.pop(key, None)
    with TemporaryDirectory() as tmp:
        os.environ["ATENDEAI_DB_PATH"] = str(Path(tmp) / "simulacao.db")
        with TestClient(app) as client:
            print("Simulação de conversa no WhatsApp (sem telefone real)")
            simulate(client, "0000000000000", "Meu pedido está atrasado e ainda não chegou")
            simulate(client, "0000000000000", "Meu pedido atrasou e quero cancelar")
            simulate(client, "0000000000000", "Meu pedido veio errado")
    print("\nFim da simulação: 3 mensagens recebidas, 3 respostas enviadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
