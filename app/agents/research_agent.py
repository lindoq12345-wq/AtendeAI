from app.assistant import CATEGORY_FAQ_QUERY
from app.faq import search_faq


def run_research_agent(message: str, category: str | None = None) -> dict:
    """Pesquisa respostas relevantes na base FAQ com a pergunta real do
    cliente; usa a consulta da categoria só como fallback quando a pergunta
    real não encontra nada."""
    results = search_faq(message, limit=3)
    query = message
    if not results and category in CATEGORY_FAQ_QUERY:
        query = CATEGORY_FAQ_QUERY[category]
        results = search_faq(query, limit=3)

    return {
        "agent": "research",
        "found": bool(results),
        "query": query,
        "results": results,
    }
