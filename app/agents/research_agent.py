from app.assistant import CATEGORY_FAQ_QUERY
from app.faq import search_faq


def run_research_agent(message: str, category: str | None = None, segment: str | None = None) -> dict:
    """Pesquisa respostas relevantes na base FAQ do segmento, com a pergunta
    real do cliente; usa a consulta da categoria só como fallback."""
    results = search_faq(message, limit=3, segment=segment)
    query = message
    if not results and category in CATEGORY_FAQ_QUERY:
        query = CATEGORY_FAQ_QUERY[category]
        results = search_faq(query, limit=3, segment=segment)

    return {
        "agent": "research",
        "found": bool(results),
        "query": query,
        "results": results,
    }
