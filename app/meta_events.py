"""Diagnóstico da Meta sem salvar conteúdo das conversas ou destinos."""
import hashlib
import logging

# O Uvicorn do contêiner não ativa INFO no logger raiz. O logger filho usa
# a configuração do servidor, sem ligar a saída de depuração do HTTPX.
trace = logging.getLogger("uvicorn.error.atendeai.meta")


def ref(message_id: object) -> str:
    """Referência curta para cruzar o aceite com os recibos, sem expor o ID."""
    if not isinstance(message_id, str) or not message_id.strip():
        return "-"
    return hashlib.sha256(message_id.encode("utf-8", errors="replace")).hexdigest()[:16]


def objects(items):
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                yield item


def values(payload):
    if not isinstance(payload, dict):
        return
    for entry in objects(payload.get("entry")):
        for change in objects(entry.get("changes")):
            value = change.get("value")
            if change.get("field") == "messages" and isinstance(value, dict):
                yield value


def numeric_code(value) -> str:
    if type(value) in (int, str):
        digits = str(value)
        if digits.isascii() and digits.isdigit() and len(digits) <= 9:
            return digits
    return "-"


def log_receipts(payload) -> int:
    """Só observar. Um recibo não é um pedido e nunca provoca reenvio."""
    count = 0
    for value in values(payload):
        for receipt in objects(value.get("statuses")):
            state = receipt.get("status")
            key = ref(receipt.get("id"))
            if key == "-" or state not in ("sent", "delivered", "read", "failed"):
                continue
            count += 1
            if state == "failed":
                codes = [numeric_code(e.get("code")) for e in objects(receipt.get("errors"))]
                trace.warning("Meta recibo=failed saida=%s code=%s", key, ",".join(codes[:5]) or "-")
            else:
                trace.info("Meta recibo=%s saida=%s", state, key)
    return count


def accepted_ref(response) -> str:
    """Não transformar uma falha de leitura de um 2xx em envio duplicado."""
    try:
        data = response.json()
    except (AttributeError, ValueError):
        return "-"
    if isinstance(data, dict):
        for message in objects(data.get("messages")):
            return ref(message.get("id"))
    return "-"
