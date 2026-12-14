"""Senha separada do painel (v0.11.0, decisão do Lindoq).

O painel (``GET /painel``) passa a aceitar uma senha própria,
separada (``ATENDEAI_PAINEL_SENHA``), além da chave de admin atual —
e a chave de admin continua funcionando exatamente como hoje (via
``X-API-Key`` ou HTTP Basic).

Regra de escopo: a senha do painel abre SÓ o painel (``GET /painel``
e os endpoints próprios ``/painel/api/*``). Ela NÃO abre a API de
transbordo (``GET /handover``, ``GET /handover/{protocolo}``) nem os
endpoints de suporte (``/suporte/*``) nem ``GET /resumo-dia``.

O valor usado aqui (``painel-teste-local``) é só exemplo para testes
locais — NUNCA uma senha real, NUNCA commitado como segredo.
Números fictícios em todos os testes.
"""
import base64

import pytest
from fastapi.testclient import TestClient

from app.handover import get_store
from app.main import app

client = TestClient(app)
ADMIN_KEY = "chave-teste-admin"
PAINEL_SENHA = "painel-teste-local"  # exemplo local; nunca senha real
NUMBER = "5562999990001"


def _basic(senha):
    return {"Authorization": "Basic " + base64.b64encode(f"tecnico:{senha}".encode()).decode()}


ADMIN_BASIC = _basic(ADMIN_KEY)
ADMIN_HEADER = {"X-API-Key": ADMIN_KEY}
PAINEL_BASIC = _basic(PAINEL_SENHA)
PAINEL_HEADER = {"X-API-Key": PAINEL_SENHA}
PAINEL_ERRADO = _basic("senha-errada")


@pytest.fixture(autouse=True)
def credenciais(monkeypatch):
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)
    monkeypatch.setenv("ATENDEAI_PAINEL_SENHA", PAINEL_SENHA)


def _ticket(store):
    return store.create_ticket(customer_number=NUMBER, category="impressora_scanner",
                               message="Impressora offline", client_id="loja-exemplo")


def test_painel_abre_com_chave_de_admin_e_com_senha_separada():
    """As duas credenciais abrem o painel (Basic e X-API-Key); sem
    nenhuma das duas, 401; senha errada, 401. A senha nunca aparece
    no HTML servido."""
    assert client.get("/painel", headers=ADMIN_BASIC).status_code == 200
    assert client.get("/painel", headers=ADMIN_HEADER).status_code == 200

    resp = client.get("/painel", headers=PAINEL_BASIC)
    assert resp.status_code == 200
    assert "Painel do técnico" in resp.text
    assert PAINEL_SENHA not in resp.text
    assert ADMIN_KEY not in resp.text
    assert client.get("/painel", headers=PAINEL_HEADER).status_code == 200

    assert client.get("/painel").status_code == 401
    assert client.get("/painel", headers=PAINEL_ERRADO).status_code == 401


def test_painel_api_resumo_abre_com_senha_do_painel():
    """O dashboard do painel (``/painel/api/resumo``) faz parte do
    painel: abre com a senha separada, como com a chave de admin."""
    assert client.get("/painel/api/resumo", headers=PAINEL_BASIC).status_code == 200
    assert client.get("/painel/api/resumo", headers=ADMIN_BASIC).status_code == 200
    assert client.get("/painel/api/resumo").status_code == 401


def test_acoes_do_painel_abrem_com_senha_do_painel():
    """Assumir/resolver são ações próprias do painel (``/painel/api/*``):
    funcionam com a senha separada."""
    store = get_store()
    ticket = _ticket(store)
    store.set_diagnostico(ticket["protocol"], equipamento="impressora",
                          suporte_status="aguardando_tecnico")
    protocol = ticket["protocol"]

    assumido = client.post(f"/painel/api/ticket/{protocol}/assumir", headers=PAINEL_BASIC)
    assert assumido.status_code == 200
    assert assumido.json()["ticket"]["status"] == "em_atendimento"

    resolvido = client.post(f"/painel/api/ticket/{protocol}/resolver", headers=PAINEL_BASIC)
    assert resolvido.status_code == 200
    assert resolvido.json()["ticket"]["status"] == "resolvido"


def test_senha_do_painel_nao_abre_handover():
    """Escopo: a senha do painel NÃO abre a API de transbordo (lista
    nem detalhe) — nem via Basic, nem via X-API-Key. A chave de admin
    continua abrindo."""
    store = get_store()
    protocol = _ticket(store)["protocol"]

    assert client.get("/handover", headers=PAINEL_BASIC).status_code == 401
    assert client.get("/handover", headers=PAINEL_HEADER).status_code == 401
    assert client.get(f"/handover/{protocol}", headers=PAINEL_BASIC).status_code == 401
    assert client.get("/handover", headers=ADMIN_BASIC).status_code == 200
    assert client.get(f"/handover/{protocol}", headers=ADMIN_HEADER).status_code == 200


def test_senha_do_painel_nao_abre_suporte_nem_resumo_dia():
    """Escopo: a senha do painel NÃO abre os endpoints de suporte
    (chamado, sessão remota) nem o resumo do dia — só a chave de
    admin abre esses."""
    store = get_store()
    protocol = _ticket(store)["protocol"]

    assert client.get(f"/suporte/chamado/{protocol}", headers=PAINEL_BASIC).status_code == 401
    assert client.get(f"/suporte/chamado/{protocol}", headers=PAINEL_HEADER).status_code == 401
    assert client.post("/suporte/sessao-remota", json={"protocol": protocol},
                       headers=PAINEL_BASIC).status_code == 401
    assert client.get("/resumo-dia", headers=PAINEL_BASIC).status_code == 401

    assert client.get(f"/suporte/chamado/{protocol}", headers=ADMIN_BASIC).status_code == 200
    assert client.get("/resumo-dia", headers=ADMIN_HEADER).status_code == 200


def test_sem_senha_do_painel_configurada_so_admin_abre(monkeypatch):
    """Sem ``ATENDEAI_PAINEL_SENHA`` no ambiente, a senha separada não
    existe: só a chave de admin abre o painel."""
    monkeypatch.delenv("ATENDEAI_PAINEL_SENHA", raising=False)
    assert client.get("/painel", headers=PAINEL_BASIC).status_code == 401
    assert client.get("/painel", headers=ADMIN_BASIC).status_code == 200
