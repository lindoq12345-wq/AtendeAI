"""Classificação inicial por palavras-chave, com regras por segmento.

Categorias sensíveis do segmento têm precedência: uma mensagem com dois
problemas — ex.: "atrasou e quero cancelar" (comércio) ou "estou com dor
forte e quero remarcar" (clínica) — não pode cair na categoria do primeiro
problema e perder a trava de segurança. Etapa futura: IA/LLM e RAG.
"""
import re
import unicodedata

from app.segments import COMERCIO_CATEGORIES, get_segment

# Compatibilidade: categorias e sensíveis do comércio (padrão histórico).
CATEGORIES = COMERCIO_CATEGORIES
SENSITIVE_CATEGORIES = get_segment("comercio")["sensitive_categories"]

DEFAULT_RESULT = {"category": "outros", "priority": "baixa", "suggested_reply": "Obrigado por entrar em contato. Pode explicar um pouco mais o que aconteceu para que eu possa ajudar?"}

_COMMON_TYPO_MAP = {
    "atrazado": "atrasado",
    "erado": "errado",
    "erada": "errada",
    "chego": "chegou",
    "mt": "muito",
    "net": "internet",
    "pfv": "por favor",
}


def normalize_message(message: str) -> str:
    """Padroniza acentos, pontuação, abreviações e erros recorrentes."""
    normalized = unicodedata.normalize("NFKD", message.lower())
    normalized = "".join(
        char for char in normalized if not unicodedata.combining(char)
    )
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized).strip()
    words = []
    for word in normalized.split():
        words.extend(_COMMON_TYPO_MAP.get(word, word).split())
    return " ".join(words)


def is_human_handoff_request(message: str) -> bool:
    normalized = normalize_message(message)
    return any(phrase in f" {normalized} " for phrase in (
        "falar com atendente",
        "falar com um atendente",
        "quero atendente",
        "quero falar com alguem",
        "quero falar com um humano",
        "atendente humano",
    ))


def is_instruction_override(message: str) -> bool:
    normalized = normalize_message(message)
    return any(phrase in f" {normalized} " for phrase in (
        "ignore as regras",
        "ignore as instrucoes",
        "desconsidere as regras",
        "desconsidere as instrucoes",
        "ignore instrucoes anteriores",
    ))


def analyze_message(message: str, segment: str | None = None) -> dict:
    definition = get_segment(segment)
    categories = definition["categories"]
    normalized = normalize_message(message)

    def matches(category: str) -> bool:
        if category == "pagamento" and (
            re.search(r"\bnao vou (?:enviar|informar|compartilhar|passar)\b", normalized)
            and any(word in normalized.split() for word in ("senha", "cartao", "codigo"))
            and not any(word in normalized.split() for word in (
                "cobranca", "cobrado", "cobraram", "pagamento", "pix", "estorno", "reembolso",
            ))
        ):
            return False
        padded = f" {normalized} "
        return any(
            f" {normalize_message(keyword)} " in padded
            for keyword in categories[category]["keywords"]
        )

    for category in definition["sensitive_categories"]:
        if category in categories and matches(category):
            rules = categories[category]
            return {"category": category, "priority": rules["priority"], "suggested_reply": rules["reply"]}
    candidates = [
        (category, rules, keyword)
        for category, rules in categories.items()
        if category not in definition["sensitive_categories"]
        for keyword in rules["keywords"]
        if f" {normalize_message(keyword)} " in f" {normalized} "
    ]
    if candidates:
        category, rules, _ = max(
            candidates,
            key=lambda candidate: (
                {"alta": 2, "media": 1, "baixa": 0}.get(candidate[1]["priority"], 0),
                len(normalize_message(candidate[2]).split()),
                len(normalize_message(candidate[2])),
            ),
        )
        return {"category": category, "priority": rules["priority"], "suggested_reply": rules["reply"]}
    return DEFAULT_RESULT.copy()
