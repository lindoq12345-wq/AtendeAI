"""Triagem: categorias sensíveis têm precedência sobre as demais.

Regressão (auditoria 2026-12-10): uma mensagem com dois problemas — ex.:
"atrasou e quero cancelar" — caía em atraso_entrega e podia não acionar a
trava de cancelamento. Pagamento e cancelamento sempre vencem a disputa.
"""
from app.assistant import assist_message
from app.agents.orchestrator import run_orchestrator
from app.triage import analyze_message, is_human_handoff_request, normalize_message


def test_cancelamento_tem_precedencia_sobre_atraso():
    result = analyze_message("Meu pedido atrasou e quero cancelar")
    assert result["category"] == "cancelamento"


def test_pagamento_tem_precedencia_sobre_atraso():
    result = analyze_message("Meu pedido atrasou e quero o reembolso no cartão")
    assert result["category"] == "pagamento"


def test_dois_problemas_acionam_revisao_humana():
    result = assist_message("Meu pedido atrasou e quero cancelar")
    assert result["category"] == "cancelamento"
    assert result["human_review_required"] is True
    assert result["review_reason"]


def test_categorias_nao_sensiveis_mantem_comportamento():
    assert analyze_message("Meu pedido está atrasado")["category"] == "atraso_entrega"
    assert analyze_message("Meu pedido veio errado")["category"] == "pedido_errado"
    assert analyze_message("Oi, tudo bem?")["category"] == "outros"


def test_erros_historicos_pt1_sao_classificados_com_seguranca():
    cases = {
        "Veio o produto errado na minha entrega": "pedido_errado",
        "Cadê meu pedido?": "atraso_entrega",
        "Quero desistir da compra": "cancelamento",
        "Não recebi o pedido e quero meu dinheiro de volta": "pagamento",
    }
    for message, expected in cases.items():
        assert analyze_message(message, segment="comercio")["category"] == expected


def test_normalizacao_portugues_cobre_acento_erro_e_abreviacao():
    assert normalize_message("pedido atrazadó, cancela ai pfv") == (
        "pedido atrasado cancela ai por favor"
    )
    assert analyze_message("pedido atrazadó", segment="comercio")["category"] == "atraso_entrega"
    assert analyze_message("cancela ai pfv", segment="comercio")["category"] == "cancelamento"
    assert analyze_message("minha conexáo tá lenta", segment="provedor")["category"] == "internet_lenta"


def test_pedido_de_atendente_forca_handover_direto():
    message = "Quero falar com um atendente"
    assert is_human_handoff_request(message)
    result = run_orchestrator(message, segment="comercio")
    assert result["human_review_required"] is True
    assert "diretamente para um atendente" in result["suggested_reply"]


def test_contestacao_nao_afirma_registro_antes_de_criar_ticket():
    result = run_orchestrator("cobrançã duplicada na fatura", segment="provedor")
    assert result["agents"]["customer"]["category"] == "contestacao_cobranca"
    assert "já registrei" not in result["suggested_reply"].lower()
    assert "vou encaminhar" in result["suggested_reply"].lower()
