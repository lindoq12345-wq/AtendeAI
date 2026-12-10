"""Orquestra a triagem inicial e a busca na FAQ do AtendeAI.

Esta etapa usa regras determinísticas; não chama um modelo de linguagem.
"""

from app.faq import search_faq
from app.triage import analyze_message

# Fallback quando a pergunta real do cliente não encontra nada na FAQ: uma
# consulta curta associada à categoria. A pergunta real sempre é usada
# primeiro — a consulta fixa nunca a substitui.
CATEGORY_FAQ_QUERY = {
    "atraso_entrega": "acompanhar pedido",
    "pedido_errado": "pedido veio errado",
    "pagamento": "problema pagamento",
    "cancelamento": "cancelamento pedido",
}

# O protótipo não pode consultar transações nem executar cancelamentos.
CATEGORIES_REQUIRING_HUMAN_REVIEW = {"pagamento", "cancelamento"}


def search_faq_for_message(message: str, category: str, limit: int = 1) -> list:
    """Busca na FAQ com a pergunta real do cliente; usa a consulta da
    categoria só como fallback quando a pergunta real não encontra nada."""
    results = search_faq(message, limit=limit)
    if results:
        return results
    fallback = CATEGORY_FAQ_QUERY.get(category)
    if fallback:
        return search_faq(fallback, limit=limit)
    return []


def assist_message(message: str) -> dict:
    """Classifica a mensagem, procura uma FAQ relacionada e indica revisão humana."""
    triage = analyze_message(message)
    category = triage["category"]
    matches = search_faq_for_message(message, category, limit=1)
    faq_match = matches[0] if matches else None

    human_review_required = (
        faq_match is None or category in CATEGORIES_REQUIRING_HUMAN_REVIEW
    )

    if category in CATEGORIES_REQUIRING_HUMAN_REVIEW:
        review_reason = (
            "A solicitação envolve pagamento ou cancelamento e precisa de validação humana; "
            "o protótipo não executa transações nem cancela pedidos."
        )
    elif faq_match is None:
        review_reason = (
            "Nenhuma resposta suficientemente relacionada foi encontrada na FAQ; "
            "a solicitação deve ser analisada por uma pessoa."
        )
    else:
        review_reason = None

    return {
        "category": category,
        "priority": triage["priority"],
        "suggested_reply": triage["suggested_reply"],
        "faq_match": faq_match,
        "human_review_required": human_review_required,
        "review_reason": review_reason,
    }
