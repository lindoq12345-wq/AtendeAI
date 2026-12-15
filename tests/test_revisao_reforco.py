"""Reforço da revisão 0.11.0: reinício, mesmo horário e caminho feliz do painel.

Os 5 testes de aceitação estão em tests/test_revisao.py (arquivo do Codex,
intocado). Estes 3 cobrem o que a revisão pediu para reforçar: a repetição
sobrevive ao reinício do processo, o histórico com o mesmo horário mantém
a ordem de chegada, e o painel resolve um chamado com o guia em espera
mudando fila + suporte + resolução juntos.
"""
from datetime import datetime

from fastapi import HTTPException

from app import main, whatsapp
from app.client_config import load_client_config
from app.handover import get_store


def enviar(texto, evento):
    config = load_client_config(path="/nonexistent/cliente.json")
    config["segment"] = "suporte_tecnico"
    return whatsapp.compose_reply("5562900000001", texto, config=config, message_id=evento)


def abrir():
    enviar("Minha impressora está offline", "m1")
    return get_store().list_tickets()[0][0]["protocol"]


def test_reentrega_apos_reinicio_nao_avanca():
    protocolo = abrir()
    enviar("Não aparece", "m2")
    antes = get_store().get_ticket(protocolo)["perguntas_respostas"]
    # Reinício do processo: só a memória some; o banco temporário fica.
    whatsapp.reset_state()
    enviar("Não aparece", "m2")
    assert get_store().get_ticket(protocolo)["perguntas_respostas"] == antes


def test_historico_mesmo_horario_mantem_ordem():
    store = get_store()
    agora = datetime.now()
    for i in range(5):
        store.record_message(customer_number="5562900000005", direction="in", text=str(i),
                             category="outros", protocol="", now=agora)
    conversa = store.list_messages("5562900000005", "default")
    assert [item["text"] for item in conversa] == [str(i) for i in range(5)]


def test_resolver_guia_aguardando_muda_tudo_junto():
    protocolo = abrir()
    store = get_store()
    store.update_suporte_status(protocolo, "aguardando_tecnico")
    ticket = main.painel_resolver(protocolo)["ticket"]
    assert ticket["status"] == "resolvido"
    assert ticket["suporte_status"] == "resolvido"
    assert ticket["resolucao"] == "tecnico"


def test_assumir_guia_aberto_via_api_nao_muda_nada():
    protocolo = abrir()
    try:
        main.painel_assumir(protocolo)
    except HTTPException as erro:
        assert erro.status_code == 409
    else:
        raise AssertionError("assumir com guia aberto deveria recusar com 409")
    ticket = get_store().get_ticket(protocolo)
    assert (ticket["status"], ticket["suporte_status"]) == ("pendente", "aberto")
