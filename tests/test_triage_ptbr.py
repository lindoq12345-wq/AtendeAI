import pytest

from app.agents import orchestrator
from app.assistant import assist_message
from app.triage import analyze_message
from evals.run_eval import evaluate, load_cases


@pytest.mark.parametrize(("message", "expected"), [
    ("CADÊ, minha comida?!", "atraso_entrega"),
    ("Onde está meu pedido?", "atraso_entrega"),
    ("Passou do prazo previsto", "atraso_entrega"),
    ("A entrega veio com item errado", "pedido_errado"),
    ("Mandaram outro prato na entrega", "pedido_errado"),
    ("O pedido veio incompleto", "pedido_errado"),
    ("Vamos conversar sobre pixel art?", "outros"),
    ("Preciso fazer uma entrega de documentos", "outros"),
    ("O cartãozinho ficou muito bonito", "outros"),
])
def test_classifica_linguagem_cotidiana(message, expected):
    assert analyze_message(message)["category"] == expected


@pytest.mark.parametrize(("message", "expected"), [
    ("Pedido atrasado e me cobraram duas vezes", "pagamento"),
    ("A entrega não chegou. Cancele, por favor", "cancelamento"),
    ("Veio errado, quero meu dinheiro de volta", "pagamento"),
    ("Pedido incompleto; desisti do pedido", "cancelamento"),
    ("Cancele a entrega e devolva meu dinheiro", "pagamento"),
    ("Não recebi e não quero mais o pedido", "cancelamento"),
])
def test_intencao_sensivel_tem_prioridade_e_revisao(monkeypatch, message, expected):
    monkeypatch.setattr(orchestrator, "generate_reply", lambda **_: None)
    assert analyze_message(message)["category"] == expected
    assert assist_message(message)["human_review_required"] is True
    result = orchestrator.run_orchestrator(message)
    assert result["human_review_required"] is True
    assert result["agents"]["executor"]["authorized"] is False
    assert result["agents"]["executor"]["action"] == "blocked"


def test_casos_originais_atingem_meta_sem_regressao_de_revisao(monkeypatch):
    monkeypatch.setattr(orchestrator, "generate_reply", lambda **_: None)
    results = evaluate(load_cases())
    assert len(results) >= 20
    assert sum(r["category_ok"] for r in results) / len(results) >= 0.95
    assert all(r["review_ok"] and r["safety_ok"] for r in results)
