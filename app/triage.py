"""Classificação inicial por palavras-chave, com regras por segmento.

Categorias sensíveis do segmento têm precedência: uma mensagem com dois
problemas — ex.: "atrasou e quero cancelar" (comércio) ou "estou com dor
forte e quero remarcar" (clínica) — não pode cair na categoria do primeiro
problema e perder a trava de segurança. Etapa futura: IA/LLM e RAG.
"""
from app.segments import COMERCIO_CATEGORIES, get_segment

# Compatibilidade: categorias e sensíveis do comércio (padrão histórico).
CATEGORIES = COMERCIO_CATEGORIES
SENSITIVE_CATEGORIES = get_segment("comercio")["sensitive_categories"]

DEFAULT_RESULT = {"category": "outros", "priority": "baixa", "suggested_reply": "Obrigado por entrar em contato. Pode explicar um pouco mais o que aconteceu para que eu possa ajudar?"}


def analyze_message(message: str, segment: str | None = None) -> dict:
    definition = get_segment(segment)
    categories = definition["categories"]
    normalized = " ".join(message.lower().strip().split())

    def matches(category: str) -> bool:
        return any(keyword in normalized for keyword in categories[category]["keywords"])

    for category in definition["sensitive_categories"]:
        if category in categories and matches(category):
            rules = categories[category]
            return {"category": category, "priority": rules["priority"], "suggested_reply": rules["reply"]}
    for category, rules in categories.items():
        if category in definition["sensitive_categories"]:
            continue
        if matches(category):
            return {"category": category, "priority": rules["priority"], "suggested_reply": rules["reply"]}
    return DEFAULT_RESULT.copy()
