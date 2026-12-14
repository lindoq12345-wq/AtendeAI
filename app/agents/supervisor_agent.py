from app.segments import get_segment


def run_supervisor_agent(
    research: dict,
    executor: dict,
    category: str,
    segment: str | None = None,
) -> dict:
    """Supervisiona os resultados dos agentes, pelas regras do segmento.

    Quando exige revisão humana, diz o motivo (``review_reason``) — é
    esse motivo que vai para o ticket da fila, nunca um motivo inventado
    em outro lugar.
    """
    sensitive = set(get_segment(segment)["sensitive_categories"])
    reasons = []
    if not research["found"]:
        reasons.append("nenhuma resposta suficientemente relacionada foi encontrada na FAQ")
    if executor["requires_human"]:
        reasons.append("a ação pedida exige um humano (o executor não executa transações)")
    if category in sensitive:
        reasons.append("a categoria é sensível do segmento e precisa de validação humana")
    requires_human = bool(reasons)

    return {
        "agent": "supervisor",
        "approved": not requires_human,
        "requires_human": requires_human,
        "decision": "human_review" if requires_human else "approved",
        "review_reason": ("; ".join(reasons) + "." if reasons else None),
    }
