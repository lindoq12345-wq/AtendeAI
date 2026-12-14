"""Guia de suporte no WhatsApp (v0.11.0, decisão do Lindoq).

O guia passa a ser acionado também no webhook (``compose_reply``)
quando o segmento do cliente é ``suporte_tecnico`` — sem tirar o
acesso por painel/API (``POST /suporte/iniciar`` e
``POST /suporte/responder`` continuam iguais, cobertos por
``test_diagnostico.py``).

O que esta suíte prova (simulado, número fictício, sem WhatsApp real):
- fluxo completo do guia via webhook: impressora offline e Wi-Fi sem
  internet de ponta a ponta, com o chamado fechado como resolvido
  pelo guia ou encaminhado ao técnico com o diagnóstico organizado;
- a sessão de diagnóstico não re-pergunta o que já foi perguntado;
- categoria fora do guia no mesmo segmento segue o fluxo normal;
- a FAQ real (2ª via) e a identificação continuam intactas quando o
  segmento NÃO é suporte_tecnico (provedor).
"""
from datetime import datetime

import app.whatsapp as whatsapp
from app.client_config import load_client_config
from app.handover import get_store
from app.identification import IDENTIFICATION_REQUEST

BUSINESS_TIME = datetime(2026, 12, 11, 10, 0)  # sexta, 10h
NUMBER = "5562900000001"
OTHER_NUMBER = "5562900000002"


def _config(segment, business_name="Suporte Exemplo"):
    config = load_client_config(path="/nonexistent/cliente.json")
    config["segment"] = segment
    config["business_name"] = business_name
    return config


def _reply(number, text, segment="suporte_tecnico", now=BUSINESS_TIME):
    return whatsapp.compose_reply(number, text, now=now, config=_config(segment))


def _ticket_do_numero(number):
    tickets, total = get_store().list_tickets()
    assert total == 1
    assert tickets[0]["customer_number"] == number
    return tickets[0]


def test_guia_impressora_offline_via_webhook_ate_o_tecnico():
    """Impressora offline pelo webhook: 2 perguntas, 2 verificações,
    nada resolveu — vai ao técnico com o diagnóstico organizado."""
    reply = _reply(NUMBER, "Minha impressora HP DeskJet 2776 está offline")
    assert "Ela aparece na lista de impressoras do computador?" in reply
    ticket = _ticket_do_numero(NUMBER)
    assert ticket["category"] == "impressora_scanner"
    assert ticket["equipamento"] == "impressora"
    assert ticket["modelo"] == "HP DeskJet 2776"
    assert ticket["suporte_status"] == "aberto"

    # A 2ª mensagem não repete a pergunta 1: avança para a pergunta 2.
    reply = _reply(NUMBER, "Não aparece")
    assert "Ela aparece na lista" not in reply
    assert "O cabo está conectado dos dois lados" in reply

    reply = _reply(NUMBER, "Sim, está tudo conectado e ligada")
    assert "Desligue a impressora, espere 10 segundos" in reply

    reply = _reply(NUMBER, "Não apareceu")
    assert "Reinicie o computador" in reply

    reply = _reply(NUMBER, "Continua sem aparecer")
    assert "Não consegui resolver por aqui" in reply
    assert ticket["protocol"] in reply
    assert "técnico vai assumir" in reply

    ticket = _ticket_do_numero(NUMBER)
    assert ticket["suporte_status"] == "aguardando_tecnico"
    assert ticket["diagnostico"]
    assert "driver" in ticket["diagnostico"].lower()
    import json
    perguntas = json.loads(ticket["perguntas_respostas"])
    assert len(perguntas) == 2
    assert all(p["resposta"] for p in perguntas)
    verificacoes = json.loads(ticket["verificacoes_tentadas"])
    assert len(verificacoes) == 2
    assert all(v["resultado"] == "nao_resolveu" for v in verificacoes)


def test_guia_wifi_sem_internet_via_webhook_resolve():
    """Wi-Fi sem internet pelo webhook: pergunta, verificação, resolveu
    — o chamado fecha como resolvido pelo guia, com o passo registrado."""
    reply = _reply(NUMBER, "Meu Wi-Fi está conectado mas sem internet")
    assert "É só no celular ou no notebook também não navega?" in reply

    reply = _reply(NUMBER, "Só no celular")
    assert "A luz de internet do roteador" in reply
    assert "É só no celular" not in reply  # não re-pergunta

    reply = _reply(NUMBER, "A luz está acesa")
    assert "Desligue o roteador da tomada, espere 30 segundos" in reply

    reply = _reply(NUMBER, "Voltou a funcionar")
    assert "Que bom! Vou fechar seu chamado como resolvido" in reply

    ticket = _ticket_do_numero(NUMBER)
    assert ticket["category"] == "wifi_rede"
    assert ticket["status"] == "resolvido"
    assert ticket["suporte_status"] == "resolvido"
    assert ticket["resolucao"] == "guia"
    assert "roteador" in (ticket["passo_resolucao"] or "").lower()
    assert ticket["diagnostico"].startswith("Resolvido pelo guia:")


def test_guia_nao_entra_em_categoria_fora_do_guia():
    """No mesmo segmento, categoria sensível (pagamento) não abre o
    guia: segue o fluxo normal, com revisão humana, sem sessão de
    diagnóstico ativa."""
    reply = _reply(NUMBER, "Quero saber sobre o pagamento do suporte")
    assert "Ela aparece na lista" not in reply
    assert "luz de internet" not in reply
    assert get_store().find_active_diagnostico(NUMBER, "default") is None


def test_faq_real_e_identificacao_intactas_fora_do_suporte_tecnico():
    """Segmento provedor: 2ª via responde pela FAQ real e pede o nome
    completo — o guia não entra. A 2ª via resolve direto pela FAQ, sem
    ticket novo (comportamento validado ao vivo em 14/12): o nome
    enviado depois fica só na conversa. Já a negociação, que abre
    ticket, registra o nome completo nele."""
    reply = _reply(OTHER_NUMBER, "Quero a segunda via da minha fatura", segment="provedor")
    assert "segunda via" in reply.lower()
    assert IDENTIFICATION_REQUEST in reply
    assert "Ela aparece na lista" not in reply
    assert "luz de internet" not in reply
    # A 2ª via não abre sessão de diagnóstico nem ticket.
    assert get_store().find_active_diagnostico(OTHER_NUMBER, "default") is None
    tickets, total = get_store().list_tickets()
    assert total == 0

    reply = _reply(OTHER_NUMBER, "João Silva Teste", segment="provedor")
    assert "Obrigado, João! Anotei seu nome aqui na conversa." in reply

    # Negociação: fluxo sensível com ticket — o nome registra no ticket.
    reply = _reply(OTHER_NUMBER, "Quero negociar minha fatura", segment="provedor")
    assert IDENTIFICATION_REQUEST in reply
    reply = _reply(OTHER_NUMBER, "João Silva Teste", segment="provedor")
    assert "Obrigado, João!" in reply
    assert "Registrei seu nome completo" in reply
    ticket = _ticket_do_numero(OTHER_NUMBER)
    assert ticket["customer_name"] == "João Silva Teste"
    assert ticket["category"] == "negociacao_fatura"


def test_los_no_provedor_nao_abre_o_guia():
    """LOS vermelha no provedor: FAQ real, sem guia e sem identificação
    (não é fluxo sensível)."""
    reply = _reply(OTHER_NUMBER, "A luz LOS tá vermelha", segment="provedor")
    assert "nome completo" not in reply
    assert "Ela aparece na lista" not in reply
    assert get_store().find_active_diagnostico(OTHER_NUMBER, "default") is None
