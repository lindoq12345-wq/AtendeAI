from app.segments import get_segment

SENSITIVE_CATEGORIES = set(get_segment("comercio")["sensitive_categories"])


def run_executor_agent(category: str, segment: str | None = None) -> dict:
    """Controla ações que podem exigir execução, pelas regras do segmento."""
    sensitive = set(get_segment(segment)["sensitive_categories"])

    if category in sensitive:
        return {
            "agent": "executor",
            "authorized": False,
            "requires_human": True,
            "action": "blocked",
            "reason": "Ação sensível exige validação humana.",
        }

    return {
        "agent": "executor",
        "authorized": False,
        "requires_human": False,
        "action": "not_needed",
        "reason": "Nenhuma execução externa é necessária.",
    }
