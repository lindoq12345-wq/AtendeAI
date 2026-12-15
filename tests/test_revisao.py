"""Casos de regressão para a versão 0.11.0. Rodar dentro de tests/ com o conftest.py do projeto."""
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from app import main, whatsapp
from app.client_config import load_client_config
from app.handover import get_store, MAX_LIMIT


def enviar(texto, evento):
    config = load_client_config(path="/nonexistent/cliente.json")
    config["segment"] = "suporte_tecnico"
    return whatsapp.compose_reply("5562900000001", texto, config=config, message_id=evento)


def abrir():
    enviar("Minha impressora está offline", "m1")
    return get_store().list_tickets()[0][0]["protocol"]


def test_reentrega_nao_responde_pergunta_pelo_cliente():
    protocolo = abrir()
    antes = get_store().get_ticket(protocolo)["perguntas_respostas"]
    enviar("Minha impressora está offline", "m1")
    assert get_store().get_ticket(protocolo)["perguntas_respostas"] == antes


def test_negacao_nao_fecha_chamado():
    protocolo = abrir()
    enviar("Não aparece", "m2")
    enviar("Sim, tudo conectado", "m3")
    enviar("Não deu certo", "m4")
    assert get_store().get_ticket(protocolo)["status"] != "resolvido"


def test_assumir_guia_aberto_deve_ser_atomico():
    protocolo = abrir()
    try:
        main.painel_assumir(protocolo)
    except HTTPException as erro:
        assert erro.status_code == 409
        esperado = ("pendente", "aberto")
    else:
        esperado = ("em_atendimento", "em_atendimento")
    ticket = get_store().get_ticket(protocolo)
    assert (ticket["status"], ticket["suporte_status"]) == esperado


def test_urgencia_posterior_a_primeira_pagina():
    store = get_store()
    inicio = datetime.now() - timedelta(minutes=5)
    for i in range(MAX_LIMIT):
        store.create_ticket(customer_number="5562900000002", category="outros",
                            message="Dúvida", now=inicio + timedelta(seconds=i))
    novo = store.create_ticket(customer_number="5562900000003", category="pagamento",
                               message="Cobrança em duplicidade")
    assert novo["category"] in main._CATEGORIAS_SENSIVEIS
    assert main.painel_resumo()["urgentes"][0]["protocol"] == novo["protocol"]


def test_historico_limitado_inclui_ultima_mensagem():
    store = get_store()
    inicio = datetime.now() - timedelta(minutes=5)
    for i in range(51):
        store.record_message(customer_number="5562900000004", direction="in", text=str(i),
                             category="outros", protocol="", now=inicio + timedelta(seconds=i))
    conversa = store.list_messages("5562900000004", "default")
    assert [item["text"] for item in conversa] == [str(i) for i in range(1, 51)]
