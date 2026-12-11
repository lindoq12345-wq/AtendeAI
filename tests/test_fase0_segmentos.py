"""Fase 0: recepção por segmento (boas-vindas, escopo, anti-golpe, limites,
transbordo com protocolo, fora de horário, config por cliente, FAQ por
segmento, mídia sem texto). Clínica e imobiliária têm regras diferentes.
"""
from datetime import datetime

import app.whatsapp as whatsapp
from app.assistant import assist_message
from app.client_config import is_business_hours, load_client_config, render_text
from app.faq import search_faq
from app.main import app
from app.triage import analyze_message
from fastapi.testclient import TestClient

client = TestClient(app)
NUMBER = "5562900000000"
BUSINESS_TIME = datetime(2026, 12, 11, 10, 0)  # sexta, 10h
OFF_TIME = datetime(2026, 12, 11, 22, 0)  # sexta, 22h


def _config(segment, name="Negócio Exemplo"):
    config = load_client_config(path="/nonexistent/cliente.json")
    config["segment"] = segment
    config["business_name"] = name
    return config


def test_config_padrao_e_comercio_e_segmento_invalido_cai_no_padrao(monkeypatch):
    monkeypatch.setenv("ATENDEAI_SEGMENT", "segmento-que-nao-existe")
    assert load_client_config(path="/nonexistent/cliente.json")["segment"] == "comercio"
    monkeypatch.setenv("ATENDEAI_SEGMENT", "imobiliaria")
    monkeypatch.setenv("ATENDEAI_BUSINESS_NAME", "Imobiliária Exemplo")
    config = load_client_config(path="/nonexistent/cliente.json")
    assert config["segment"] == "imobiliaria"
    assert config["business_name"] == "Imobiliária Exemplo"


def test_boas_vindas_clinica_tem_escopo_limites_e_antigolpe():
    welcome = render_text(_config("clinica", "Clínica Exemplo"), "welcome")
    assert "Clínica Exemplo" in welcome
    assert "não interpreto" in welcome
    assert "nunca pede senha nem código" in welcome


def test_boas_vindas_imobiliaria_e_diferente_da_clinica():
    welcome = render_text(_config("imobiliaria", "Imobiliária Exemplo"), "welcome")
    assert "visita a imóvel" in welcome
    assert "corretor" in welcome
    assert "boleto" in welcome
    assert "sintoma" not in welcome


def test_triagem_clinica_urgencia_tem_precedencia_e_vai_para_humano():
    result = analyze_message("Estou com dor forte e quero remarcar minha consulta", segment="clinica")
    assert result["category"] == "urgencia_sintoma"
    assist = assist_message("Estou com dor forte e quero remarcar", segment="clinica")
    assert assist["human_review_required"] is True
    assert assist["segment"] == "clinica"


def test_triagem_imobiliaria_negociacao_e_cobranca_vao_para_humano():
    assert analyze_message("Quero fazer uma proposta nesse apartamento", segment="imobiliaria")["category"] == "negociacao_proposta"
    assert analyze_message("Meu aluguel atrasado, quero negociar a dívida", segment="imobiliaria")["category"] == "cobranca_aluguel"
    assert assist_message("Aceita quanto nesse imóvel?", segment="imobiliaria")["human_review_required"] is True


def test_mesma_mensagem_regras_diferentes_por_segmento():
    message = "Quero cancelar"
    assert analyze_message(message, segment="comercio")["category"] == "cancelamento"
    assert analyze_message("Quero visitar o apartamento", segment="imobiliaria")["category"] == "visita_imovel"
    assert analyze_message("Quero visitar o apartamento", segment="clinica")["category"] == "outros"


def test_faq_filtra_por_segmento():
    assert search_faq("agendar consulta", segment="clinica")
    assert search_faq("agendar consulta", segment="imobiliaria") == []
    assert search_faq("segunda via boleto aluguel", segment="imobiliaria")
    assert search_faq("acompanhar pedido", segment="comercio")
    assert search_faq("acompanhar pedido", segment="clinica") == []


def test_primeira_conversa_recebe_boas_vindas_e_segunda_nao():
    config = _config("clinica", "Clínica Exemplo")
    first = whatsapp.compose_reply(NUMBER, "Quais convênios vocês aceitam?", now=BUSINESS_TIME, config=config)
    assert "Clínica Exemplo" in first
    second = whatsapp.compose_reply(NUMBER, "Quais convênios vocês aceitam?", now=BUSINESS_TIME, config=config)
    assert "Você chegou ao atendimento" not in second


def test_transbordo_tem_protocolo_e_expectativa_de_fila():
    config = _config("imobiliaria", "Imobiliária Exemplo")
    reply = whatsapp.compose_reply(NUMBER, "Quero fazer uma proposta", now=BUSINESS_TIME, config=config)
    assert "protocolo 20261211-" in reply
    assert "fila" in reply
    assert "corretor" in reply


def test_fora_de_horario_avisa_horario_de_retorno():
    config = _config("clinica", "Clínica Exemplo")
    assert is_business_hours(config, BUSINESS_TIME) is True
    assert is_business_hours(config, OFF_TIME) is False
    reply = whatsapp.compose_reply(NUMBER, "Quais convênios vocês aceitam?", now=OFF_TIME, config=config)
    assert "segunda a sexta" in reply
    assert "192" in reply


def test_midia_sem_texto_recebe_confirmacao_com_protocolo(monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda n, t: sent.append((n, t)) or True)
    payload = {
        "event": "messages.upsert",
        "instance": "atendeai",
        "data": {
            "key": {"remoteJid": f"{NUMBER}@s.whatsapp.net", "fromMe": False, "id": "MSG2"},
            "message": {"documentMessage": {"fileName": "pedido.pdf"}},
        },
    }
    response = client.post("/webhooks/whatsapp", json=payload)
    assert response.json() == {"status": "received", "media": True}
    assert len(sent) == 1
    assert "protocolo" in sent[0][1]


def test_endpoint_config_nao_expoe_segredos():
    response = client.get("/config")
    assert response.status_code == 200
    body = response.json()
    assert body["segment"] in {"clinica", "laboratorio", "provedor", "comercio", "imobiliaria"}
    assert "api_key" not in str(body).lower()
