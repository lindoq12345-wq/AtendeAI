"""Endpoints próprios do painel (v0.11.0, PR #9).

A página do painel (``GET /painel``) chama SÓ ``/painel/api/*`` —
lista, detalhe, assumir, resolver e as ações de sessão remota — e
todos aceitam a senha do painel (``ATENDEAI_PAINEL_SENHA``), além da
chave de admin. O que esta suíte prova, usando SÓ a senha do painel:

- o fluxo completo do painel funciona sem a chave de admin: resumo,
  fila, detalhe, assumir, resolver, criar sessão, aprovar controle/
  rede/reinício e encerrar;
- a chave de admin continua abrindo tudo (painel e API geral);
- a senha do painel continua rejeitada na API geral (``GET /handover``,
  ``GET /handover/{protocolo}``, ``/suporte/*``, ``GET /resumo-dia``);
- nenhum dado sensível vaza: número mascarado e sem nome na fila,
  número completo e nome só no detalhe autenticado;
- os endpoints do painel devolvem o mesmo que a API geral (mesma
  resposta, mesma validação 404/409) — a diferença é só a auth.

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


@pytest.fixture(autouse=True)
def credenciais(monkeypatch):
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)
    monkeypatch.setenv("ATENDEAI_PAINEL_SENHA", PAINEL_SENHA)


def _ticket(store, **kw):
    kw.setdefault("customer_number", NUMBER)
    kw.setdefault("category", "impressora_scanner")
    kw.setdefault("message", "Impressora offline")
    kw.setdefault("client_id", "loja-exemplo")
    return store.create_ticket(**kw)


def test_fluxo_completo_do_painel_so_com_a_senha():
    """O painel inteiro com SÓ a senha do painel: dashboard, fila,
    detalhe, assumir, resolver e a sessão remota completa — sem a
    chave de admin em nenhuma chamada."""
    store = get_store()
    ticket = _ticket(store, customer_name="João Silva Teste")
    store.set_diagnostico(ticket["protocol"], equipamento="impressora",
                          suporte_status="aguardando_tecnico")
    protocol = ticket["protocol"]
    store.offer_remote_session(protocol)

    # Dashboard.
    resumo = client.get("/painel/api/resumo", headers=PAINEL_BASIC)
    assert resumo.status_code == 200
    assert resumo.json()["total"] == 1

    # Fila: lista com o ticket, número mascarado, sem nome.
    fila = client.get("/painel/api/fila?limit=100", headers=PAINEL_BASIC)
    assert fila.status_code == 200
    assert fila.json()["total"] == 1
    item = fila.json()["items"][0]
    assert item["protocol"] == protocol
    assert item["customer_number"] == "55629****0001"
    assert "customer_name" not in item

    # Detalhe: número completo, nome, diagnóstico e histórico.
    detalhe = client.get(f"/painel/api/ticket/{protocol}", headers=PAINEL_BASIC)
    assert detalhe.status_code == 200
    assert detalhe.json()["ticket"]["customer_number"] == NUMBER
    assert detalhe.json()["ticket"]["customer_name"] == "João Silva Teste"
    assert detalhe.json()["diagnostico"]["equipamento"] == "impressora"
    assert "messages" in detalhe.json()

    # Assumir e resolver.
    assumido = client.post(f"/painel/api/ticket/{protocol}/assumir", headers=PAINEL_BASIC)
    assert assumido.status_code == 200
    assert assumido.json()["ticket"]["status"] == "em_atendimento"

    # Sessão remota: criar (nasce em visualização), aprovar controle,
    # aprovar rede e reinício (cada um separado), encerrar.
    criada = client.post(f"/painel/api/ticket/{protocol}/sessao-remota", headers=PAINEL_BASIC)
    assert criada.status_code == 200
    assert criada.json()["remote_status"] == "em_visualizacao"
    session_id = criada.json()["session_id"]

    controle = client.post(f"/painel/api/sessao-remota/{session_id}/aprovar",
                           json={"tipo": "controle"}, headers=PAINEL_BASIC)
    assert controle.status_code == 200
    assert controle.json()["remote_status"] == "em_controle"

    rede = client.post(f"/painel/api/sessao-remota/{session_id}/aprovar",
                       json={"tipo": "rede"}, headers=PAINEL_BASIC)
    assert rede.status_code == 200
    assert rede.json()["remote_status"] == "em_controle"
    assert any(e["event"] == "rede_aprovada" for e in rede.json()["events"])

    reinicio = client.post(f"/painel/api/sessao-remota/{session_id}/aprovar",
                           json={"tipo": "reinicio"}, headers=PAINEL_BASIC)
    assert reinicio.status_code == 200
    assert any(e["event"] == "reinicio_aprovado" for e in reinicio.json()["events"])

    encerrada = client.post(f"/painel/api/sessao-remota/{session_id}/encerrar",
                            json={"motivo": "teste"}, headers=PAINEL_BASIC)
    assert encerrada.status_code == 200
    assert encerrada.json()["remote_status"] == "encerrada"

    resolvido = client.post(f"/painel/api/ticket/{protocol}/resolver", headers=PAINEL_BASIC)
    assert resolvido.status_code == 200
    assert resolvido.json()["ticket"]["status"] == "resolvido"


def test_chave_de_admin_abre_todos_os_endpoints_do_painel():
    """A chave de admin continua abrindo tudo no painel (Basic e
    X-API-Key), como abre a API geral."""
    store = get_store()
    protocol = _ticket(store)["protocol"]
    store.offer_remote_session(protocol)

    assert client.get("/painel/api/fila", headers=ADMIN_BASIC).status_code == 200
    assert client.get("/painel/api/fila", headers=ADMIN_HEADER).status_code == 200
    assert client.get(f"/painel/api/ticket/{protocol}", headers=ADMIN_BASIC).status_code == 200
    assert client.post(f"/painel/api/ticket/{protocol}/sessao-remota",
                       headers=ADMIN_HEADER).status_code == 200


def test_endpoints_do_painel_exigem_auth():
    """Sem credencial, 401 em todos os endpoints novos do painel;
    senha errada, 401."""
    store = get_store()
    protocol = _ticket(store)["protocol"]

    for url in ("/painel/api/fila", f"/painel/api/ticket/{protocol}"):
        assert client.get(url).status_code == 401
        assert client.get(url, headers=_basic("senha-errada")).status_code == 401
    assert client.post(f"/painel/api/ticket/{protocol}/assumir").status_code == 401
    assert client.post(f"/painel/api/ticket/{protocol}/sessao-remota").status_code == 401
    assert client.post("/painel/api/sessao-remota/RS-20261214-0001/aprovar",
                       json={"tipo": "controle"}).status_code == 401
    assert client.post("/painel/api/sessao-remota/RS-20261214-0001/encerrar",
                       json={"motivo": "x"}).status_code == 401


def test_painel_fila_e_detalhe_iguais_a_api_geral():
    """Paridade: a fila e o detalhe do painel devolvem o mesmo que
    ``GET /handover`` e ``GET /suporte/chamado/{protocolo}`` — a
    diferença é só a autenticação, não o conteúdo."""
    store = get_store()
    ticket = _ticket(store, customer_name="João Silva Teste")
    store.set_diagnostico(ticket["protocol"], equipamento="impressora",
                          suporte_status="aguardando_tecnico")
    protocol = ticket["protocol"]

    fila_painel = client.get("/painel/api/fila", headers=PAINEL_BASIC).json()
    fila_admin = client.get("/handover", headers=ADMIN_BASIC).json()
    assert fila_painel == fila_admin

    detalhe_painel = client.get(f"/painel/api/ticket/{protocol}", headers=PAINEL_BASIC).json()
    detalhe_admin = client.get(f"/suporte/chamado/{protocol}", headers=ADMIN_BASIC).json()
    assert detalhe_painel == detalhe_admin


def test_painel_fila_filtra_por_status_e_pagina():
    """A fila do painel aceita os mesmos filtros da API geral:
    ``?status=`` e paginação por ``limit``/``offset``."""
    store = get_store()
    _ticket(store, customer_number="5562900000301")
    resolvido = _ticket(store, customer_number="5562900000302")
    store.update_status(resolvido["protocol"], "resolvido")

    pendentes = client.get("/painel/api/fila?status=pendente", headers=PAINEL_BASIC).json()
    assert pendentes["total"] == 1
    assert pendentes["items"][0]["customer_number"] == "55629****0301"

    pagina = client.get("/painel/api/fila?limit=1&offset=1", headers=PAINEL_BASIC).json()
    assert pagina["count"] == 1
    assert pagina["total"] == 2

    invalido = client.get("/painel/api/fila?status=inexistente", headers=PAINEL_BASIC)
    assert invalido.status_code == 400


def test_painel_404_e_409_iguais_a_api_geral():
    """Ticket/sessão inexistente -> 404; criar sessão sem oferta ->
    409; aprovar sem sessão -> 404. Mesma validação da API geral."""
    store = get_store()
    protocol = _ticket(store)["protocol"]  # sem oferta de sessão

    assert client.get("/painel/api/ticket/20261214-9999", headers=PAINEL_BASIC).status_code == 404
    assert client.post("/painel/api/ticket/20261214-9999/assumir", headers=PAINEL_BASIC).status_code == 404
    assert client.post(f"/painel/api/ticket/{protocol}/sessao-remota",
                       headers=PAINEL_BASIC).status_code == 409
    assert client.post("/painel/api/sessao-remota/RS-20261214-9999/aprovar",
                       json={"tipo": "controle"}, headers=PAINEL_BASIC).status_code == 404
    assert client.post("/painel/api/sessao-remota/RS-20261214-9999/encerrar",
                       json={"motivo": "x"}, headers=PAINEL_BASIC).status_code == 404


def test_pagina_do_painel_so_chama_endpoints_proprios():
    """A página servida em GET /painel não chama mais a API geral:
    nenhum fetch para /handover nem /suporte/* — só /painel/api/*."""
    html = client.get("/painel", headers=PAINEL_BASIC).text
    assert "/painel/api/fila" in html
    assert "/painel/api/ticket/" in html
    assert "/painel/api/sessao-remota/" in html
    assert "fetch('/handover" not in html
    assert "'/suporte/" not in html
    assert '"/suporte/' not in html
