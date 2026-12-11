from app.segments import get_segment


def run_supervisor_agent(
    research: dict,
    executor: dict,
    category: str,
    segment: str | None = None,
) -> dict:
    """Supervisiona os resultados dos agentes, pelas regras do segmento."""
    sensitive = set(get_segment(segment)["sensitive_categories"])
    requires_human = (
        not research["found"]
        or executor["requires_human"]
        or category in sensitive
    )

    return {
        "agent": "supervisor",
        "approved": not requires_human,
        "requires_human": requires_human,
        "decision": "human_review" if requires_human else "approved",
    }
