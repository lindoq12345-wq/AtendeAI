from app.agents.customer_agent import run_customer_agent
from app.agents.executor_agent import run_executor_agent
from app.agents.research_agent import run_research_agent
from app.agents.supervisor_agent import run_supervisor_agent
from app.llm import generate_reply
from app.triage import is_human_handoff_request

VERSION = "0.11.0"


def run_orchestrator(message: str, segment: str | None = None) -> dict:
    """Coordena os agentes do AtendeAI, com as regras do segmento."""
    from app.client_config import load_client_config
    from app.segments import segment_name

    segment = segment_name(segment or load_client_config()["segment"])
    customer = run_customer_agent(message, segment=segment)
    research = run_research_agent(message, customer["category"], segment=segment)
    executor = run_executor_agent(customer["category"], segment=segment)
    supervisor = run_supervisor_agent(
        research=research,
        executor=executor,
        category=customer["category"],
        segment=segment,
    )
    direct_handoff = is_human_handoff_request(message)
    if direct_handoff:
        supervisor.update({
            "approved": False,
            "requires_human": True,
            "decision": "human_review",
            "review_reason": "O cliente pediu atendimento humano diretamente.",
        })
        customer["suggested_reply"] = (
            "Claro, vou encaminhar você diretamente para um atendente com o histórico desta conversa."
        )

    faq_match = research["results"][0] if research["results"] else None
    requires_human = supervisor["requires_human"]

    # Fallback determinístico: FAQ (quando seguro) ou resposta por regras.
    if faq_match and not requires_human:
        reply, source = faq_match["answer"], "faq"
    else:
        reply, source = customer["suggested_reply"], "rules"

    llm_reply = None if direct_handoff else generate_reply(
        message=message,
        category=customer["category"],
        faq_answer=faq_match["answer"] if faq_match else None,
        requires_human=requires_human,
    )
    if llm_reply:
        reply, source = llm_reply, "llm"

    return {
        "project": "AtendeAI",
        "version": VERSION,
        "agents": {
            "customer": customer,
            "research": research,
            "executor": executor,
            "supervisor": supervisor,
        },
        "suggested_reply": reply,
        "reply_source": source,
        "faq_reference": faq_match,
        "human_review_required": requires_human,
        "review_reason": supervisor["review_reason"],
        "segment": segment,
    }
