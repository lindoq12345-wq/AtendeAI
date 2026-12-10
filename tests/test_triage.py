"""Triagem: categorias sensíveis têm precedência sobre as demais.

Regressão (auditoria 2026-12-10): uma mensagem com dois problemas — ex.:
"atrasou e quero cancelar" — caía em atraso_entrega e podia não acionar a
trava de cancelamento. Pagamento e cancelamento sempre vencem a disputa.
"""
from app.assistant import assist_message
from app.triage import analyze_message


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
