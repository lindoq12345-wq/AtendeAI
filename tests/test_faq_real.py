"""FAQ real do call center (validada pelo Lindoq em 14/12/2026), segmento provedor.

Cada item: a frase real do cliente encontra a resposta validada; negociação e
contestação sempre exigem revisão humana (com ticket e protocolo); nenhuma
resposta pede CPF/senha nem promete valor, desconto, estorno, ajuste ou prazo.
"""
from datetime import datetime

import pytest

import app.whatsapp as whatsapp
from app.agents.orchestrator import run_orchestrator
from app.assistant import assist_message
from app.client_config import load_client_config
from app.faq import load_faq, search_faq
from app.triage import analyze_message

SEGMENT = "provedor"
BUSINESS_TIME = datetime(2026, 12, 11, 10, 0)  # sexta, 10h
NUMBER = "5562900000000"


def _first(question):
    results = search_faq(question, segment=SEGMENT)
    assert results, f"sem resposta na FAQ para: {question}"
    return results[0]


def test_faq_real_tem_sete_itens_provedor_e_nenhum_exemplo():
    items = load_faq()
    provedor = [item for item in items if item.get("segment") == "provedor"]
    assert len(provedor) == 7
    assert all(not item.get("example") for item in provedor)
    assert len(items) == 25
    counts = {}
    for item in items:
        counts[item.get("segment", "comercio")] = counts.get(item.get("segment", "comercio"), 0) + 1
    assert counts == {"comercio": 6, "clinica": 4, "laboratorio": 3, "provedor": 7, "imobiliaria": 5}


def test_segunda_via_responde_app_site_link():
    first = _first("Quero a segunda via da minha fatura")
    assert first["question"] == "Como pedir a segunda via da fatura?"
    assert "aplicativo" in first["answer"]
    assert "site" in first["answer"]
    assert "link" in first["answer"]


def test_segunda_via_fatura_nao_chegou():
    assert _first("Minha fatura não chegou")["question"] == "Como pedir a segunda via da fatura?"


def test_segunda_via_boleto_perdido_resolve_pelo_caminho_real():
    # "Perdi o boleto" não casa direto na busca (forma verbal "perdi"), mas o
    # caminho real do bot (triagem -> fatura -> consulta da categoria) encontra.
    result = assist_message("Perdi o boleto", segment=SEGMENT)
    assert result["category"] == "fatura"
    assert result["human_review_required"] is False
    assert result["faq_match"]["question"] == "Como pedir a segunda via da fatura?"


def test_negociacao_responde_sem_valores():
    for phrase in ["Quero negociar minha fatura", "Tem desconto?", "Posso parcelar?"]:
        first = _first(phrase)
        assert first["question"] == "Como negociar a fatura, pedir desconto ou parcelar?"
        assert "não informo valores" in first["answer"]
        assert "R$" not in first["answer"]


def test_los_responde_central_e_falha_massiva():
    for phrase in ["A luz LOS tá vermelha", "Sem internet, LOS vermelho"]:
        first = _first(phrase)
        assert first["question"] == "A luz LOS está vermelha, o que fazer?"
        assert "central" in first["answer"]
        assert "falha" in first["answer"]
        assert "região" in first["answer"]


def test_reboot_responde_reset_nunca_e_ont_separada():
    for phrase in ["Como reinicia o modem?", "Como reiniciar o modem?", "reboot do modem"]:
        first = _first(phrase)
        assert first["question"] == "Como reiniciar o modem (reboot)?"
        assert "Nunca aperte o botão reset" in first["answer"]
        assert "ONT" in first["answer"]
        assert "30 segundos" in first["answer"]


def test_wifi_responde_app_ou_pagina_e_nunca_pede_senha():
    for phrase in ["Quero trocar a senha do Wi-Fi", "Como configuro o Wi-Fi?"]:
        first = _first(phrase)
        assert first["question"] == "Como trocar a senha do Wi-Fi?"
        assert "aplicativo" in first["answer"]
        assert "página do roteador" in first["answer"]
        assert "Nunca me envie sua senha" in first["answer"]


def test_apn_responde_sms_automatico():
    for phrase in ["Configurar APN", "Meu celular não tem internet"]:
        first = _first(phrase)
        assert first["question"] == "Como configurar o APN do celular?"
        assert "SMS" in first["answer"]


def test_contestacao_pergunta_tres_coisas_e_sem_prazo():
    for phrase in ["Minha fatura veio errada", "Quero contestar essa cobrança", "Cobraram um valor que não é meu"]:
        first = _first(phrase)
        assert first["question"] == "Como contestar uma cobrança errada na fatura?"
        assert "qual fatura" in first["answer"]
        assert "qual valor" in first["answer"]
        assert "o que está errado" in first["answer"]
        assert "72h" not in first["answer"]
        assert "72 horas" not in first["answer"]


@pytest.mark.parametrize(
    "phrase,category",
    [
        ("Quero negociar minha fatura", "negociacao_fatura"),
        ("Tem desconto?", "negociacao_fatura"),
        ("Posso parcelar?", "negociacao_fatura"),
        ("Minha fatura veio errada", "contestacao_cobranca"),
        ("Quero contestar essa cobrança", "contestacao_cobranca"),
        ("Cobraram um valor que não é meu", "contestacao_cobranca"),
        ("A luz LOS tá vermelha", "sem_conexao"),
        ("Como reinicia o modem?", "sem_conexao"),
        ("Meu celular não tem internet", "apn_celular"),
        ("Configurar APN", "apn_celular"),
        ("Como configuro o Wi-Fi?", "wifi_senha"),
        ("Quero a segunda via da minha fatura", "fatura"),
    ],
)
def test_triagem_provedor_classifica_faq_real(phrase, category):
    assert analyze_message(phrase, segment=SEGMENT)["category"] == category


@pytest.mark.parametrize(
    "phrase,needs_human",
    [
        ("Quero negociar minha fatura", True),
        ("Tem desconto?", True),
        ("Minha fatura veio errada", True),
        ("Quero contestar essa cobrança", True),
        ("Cobraram um valor que não é meu", True),
        ("Quero a segunda via da minha fatura", False),
        ("A luz LOS tá vermelha", False),
        ("Como reinicia o modem?", False),
        ("Configurar APN", False),
        ("Quero trocar a senha do Wi-Fi", False),
    ],
)
def test_assist_provedor_revisao_humana_por_categoria(phrase, needs_human):
    result = assist_message(phrase, segment=SEGMENT)
    assert result["human_review_required"] is needs_human
    assert result["segment"] == SEGMENT


def test_assist_segunda_via_traz_faq_e_nao_vai_para_humano():
    result = assist_message("Quero a segunda via da minha fatura", segment=SEGMENT)
    assert result["human_review_required"] is False
    assert result["faq_match"]["question"] == "Como pedir a segunda via da fatura?"
    assert result["review_reason"] is None


def test_orquestrador_negociacao_e_contestacao_vem_das_regras_e_vai_para_humano():
    for phrase in ["Quero negociar minha fatura", "Minha fatura veio errada"]:
        result = run_orchestrator(phrase, segment=SEGMENT)
        assert result["version"] == "0.10.0"
        assert result["human_review_required"] is True
        assert result["agents"]["supervisor"]["decision"] == "human_review"
        assert result["agents"]["executor"]["action"] == "blocked"
        assert result["reply_source"] == "rules"
        assert result["faq_reference"] is not None


def test_orquestrador_segunda_via_e_los_respondem_pela_faq():
    result = run_orchestrator("Quero a segunda via da minha fatura", segment=SEGMENT)
    assert result["human_review_required"] is False
    assert result["reply_source"] == "faq"
    assert "aplicativo" in result["suggested_reply"]
    result = run_orchestrator("A luz LOS tá vermelha", segment=SEGMENT)
    assert result["human_review_required"] is False
    assert result["reply_source"] == "faq"
    assert "central" in result["suggested_reply"]


def test_whatsapp_negociacao_cria_ticket_com_protocolo():
    config = load_client_config(path="/nonexistent/cliente.json")
    config["segment"] = SEGMENT
    config["business_name"] = "Provedor Exemplo"
    reply = whatsapp.compose_reply(NUMBER, "Quero negociar minha fatura", now=BUSINESS_TIME, config=config)
    assert "protocolo 20261211-" in reply
    assert "negociação de fatura" in reply
    assert "não informo valores" in reply


def test_faq_real_nunca_pede_cpf_ou_senha_nem_promete_valor_ou_prazo():
    forbidden = ["cpf", "R$", "72h", "72 horas"]
    requests = ["informe sua senha", "digite sua senha", "qual sua senha", "me passe sua senha", "informe seu cpf", "digite seu cpf"]
    for item in load_faq():
        if item.get("segment") != SEGMENT or item.get("example"):
            continue
        text = item["answer"].lower()
        for bad in forbidden:
            assert bad not in text, item["question"]
        for req in requests:
            assert req not in text, item["question"]
