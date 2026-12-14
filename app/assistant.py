"""Orquestra a triagem inicial e a busca na FAQ do AtendeAI.

Esta etapa usa regras determinísticas; não chama um modelo de linguagem.
As regras (categorias sensíveis) e a FAQ são do segmento do cliente.
"""

from app.client_config import load_client_config
from app.faq import search_faq
from app.segments import get_segment, segment_name
from app.triage import analyze_message

# Fallback quando a pergunta real do cliente não encontra nada na FAQ: uma
# consulta curta associada à categoria. A pergunta real sempre é usada
# primeiro — a consulta fixa nunca a substitui.
CATEGORY_FAQ_QUERY = {
    "atraso_entrega": "acompanhar pedido",
    "pedido_errado": "pedido veio errado",
    "pagamento": "problema pagamento",
    "cancelamento": "cancelamento pedido",
    "agendamento": "agendar consulta",
    "agendamento_coleta": "agendar coleta exame",
    "convenio_valores": "convênios aceitos",
    "preparo_exame": "preparo jejum exame",
    "resultado_exame": "resultado exame",
    "sem_conexao": "sem conexão internet",
    "internet_lenta": "internet lenta",
    "wifi_senha": "trocar senha wi-fi",
    "fatura": "segunda via fatura",
    "contestacao_cobranca": "contestação cobrança fatura",
    "negociacao_fatura": "negociar fatura desconto parcelar",
    "apn_celular": "configurar apn celular",
    "visita_tecnica": "visita técnica",
    "visita_imovel": "visita imóvel",
    "segunda_via_boleto": "segunda via boleto aluguel",
    "financiamento_documentacao": "documentos financiamento imóvel",
    "cobranca_aluguel": "cobrança aluguel negociação",
    "negociacao_proposta": "proposta negociação imóvel",
    "manutencao_imovel": "manutenção imóvel reparo",
}

# Compatibilidade: sensíveis do comércio. O conjunto real vem do segmento.
CATEGORIES_REQUIRING_HUMAN_REVIEW = set(get_segment("comercio")["sensitive_categories"])


def search_faq_for_message(message: str, category: str, limit: int = 1, segment: str | None = None) -> list:
    """Busca na FAQ com a pergunta real do cliente; usa a consulta da
    categoria só como fallback quando a pergunta real não encontra nada."""
    results = search_faq(message, limit=limit, segment=segment)
    if results:
        return results
    fallback = CATEGORY_FAQ_QUERY.get(category)
    if fallback:
        return search_faq(fallback, limit=limit, segment=segment)
    return []


def assist_message(message: str, segment: str | None = None) -> dict:
    """Classifica a mensagem, procura uma FAQ relacionada e indica revisão humana."""
    segment = segment_name(segment or load_client_config()["segment"])
    triage = analyze_message(message, segment=segment)
    category = triage["category"]
    matches = search_faq_for_message(message, category, limit=1, segment=segment)
    faq_match = matches[0] if matches else None

    sensitive = set(get_segment(segment)["sensitive_categories"])
    human_review_required = faq_match is None or category in sensitive

    if category in sensitive:
        review_reason = (
            "A solicitação envolve assunto sensível do segmento e precisa de validação humana; "
            "o protótipo não executa transações, negociações nem interpreta casos de saúde."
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
        "segment": segment,
    }
