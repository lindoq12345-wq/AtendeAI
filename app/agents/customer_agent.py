from app.triage import analyze_message


def run_customer_agent(message: str, segment: str | None = None) -> dict:
    """Analisa a mensagem e prepara uma resposta inicial ao cliente."""
    result = analyze_message(message, segment=segment)

    return {
        "agent": "customer",
        "category": result["category"],
        "priority": result["priority"],
        "suggested_reply": result["suggested_reply"],
    }
