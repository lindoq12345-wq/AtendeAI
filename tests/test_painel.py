"""Testes do painel do técnico (v0.11.0).

O que esta suíte prova (sem máquina real, sem navegador):
- GET /painel exige autenticação (Basic Auth com a chave de admin) e
  serve HTML sem expor a chave;
- o dashboard (GET /painel/api/resumo) traz as contagens e os casos
  mais urgentes no topo (sensível primeiro, mais antigo primeiro);
- polling repetido não quebra nada;
- nenhum dado sensível vaza: número mascarado na lista, nome completo
  só no detalhe autenticado;
- ações do painel (assumir, resolver, sessão remota) funcionam com
  Basic Auth nos endpoints que já existiam.

Números fictícios em todos os testes.
"""
import base64

from fastapi.testclient import TestClient

from app.handover import get_store
from app.main import app

client = TestClient(app)
ADMIN_KEY = "chave-teste-admin"
ADMIN = {"X-API-Key": ADMIN_KEY}
BASIC = {"Authorization": "Basic " + base64.b64encode(f"tecnico:{ADMIN_KEY}".encode()).decode()}
BASIC_ERRADO = {"Authorization": "Basic " + base64.b64encode(b"tecnico:errada").decode()}
NUMBER = "5562999990001"


def _ticket(store, **kw):
    kw.setdefault("customer_number", NUMBER)
    kw.setdefault("category", "sem_conexao")
    kw.setdefault("message", "internet caiu")
    kw.setdefault("client_id", "loja-exemplo")
    return store.create_ticket(**kw)


def test_painel_exige_auth_e_serve_html_sem_a_chave(monkeypatch):
    """Sem auth: 401 com WWW-Authenticate (o navegador abre o login).
    Com Basic Auth: 200, HTML do painel, sem a chave em lugar nenhum."""
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)

    sem_auth = client.get("/painel")
    assert sem_auth.status_code == 401
    assert "Basic" in sem_auth.headers.get("WWW-Authenticate", "")
    assert client.get("/painel", headers=BASIC_ERRADO).status_code == 401

    resp = client.get("/painel", headers=BASIC)
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "Painel do técnico" in resp.text
    assert "dashboard" in resp.text
    assert "Mais urgentes" in resp.text
    assert ADMIN_KEY not in resp.text
    # O polling está no HTML (15s) e o alerta, também.
    assert "15000" in resp.text
    assert "alerta" in resp.text


def test_painel_tambem_aceita_x_api_key(monkeypatch):
    """A API continua aceitando X-API-Key; o Basic é uma forma a mais,
    não um substituto — nenhum teste antigo de auth quebra."""
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)
    assert client.get("/painel", headers=ADMIN).status_code == 200
    assert client.get("/handover", headers=BASIC).status_code == 200
    assert client.get("/handover").status_code == 401


def test_dashboard_resumo_e_urgentes(monkeypatch):
    """Dashboard: abertos/aguardando, resolvidos pelo guia, sessões
    ativas; urgentes = sensível primeiro, mais antigo primeiro."""
    from datetime import datetime

    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)
    store = get_store()
    dia = datetime.now()
    # 1) contestação (sensível) — a mais urgente, mesmo sendo a mais nova.
    store.create_ticket(customer_number="5562900000101", category="contestacao_cobranca",
                        message="Fatura veio errada", client_id="loja-exemplo", now=dia)
    # 2) impressora aguardando técnico (suporte, não sensível).
    impressora = store.create_ticket(customer_number="5562900000102", category="impressora_scanner",
                                     message="Impressora offline", client_id="loja-exemplo", now=dia)
    store.set_diagnostico(impressora["protocol"], equipamento="impressora",
                          suporte_status="aguardando_tecnico", now=dia)
    # 3) webcam resolvida pelo guia (não entra nos urgentes).
    webcam = store.create_ticket(customer_number="5562900000103", category="perifericos",
                                 message="Webcam não reconhecida", client_id="loja-exemplo", now=dia)
    store.set_diagnostico(webcam["protocol"], equipamento="periférico",
                          suporte_status="resolvido", resolucao="guia", now=dia)
    store.update_status(webcam["protocol"], "resolvido", now=dia)

    resp = client.get("/painel/api/resumo", headers=BASIC)
    assert resp.status_code == 200
    resumo = resp.json()
    assert resumo["total"] == 3
    assert resumo["abertos"] == 2
    assert resumo["aguardando_tecnico"] == 1
    assert resumo["resolvidos_pelo_guia"] == 1
    assert resumo["sessoes_remotas_ativas"] == 0
    urgentes = [u["protocol"] for u in resumo["urgentes"]]
    assert resumo["urgentes"][0]["category"] == "contestacao_cobranca"
    assert resumo["urgentes"][0]["motivo"] == "categoria sensível"
    assert resumo["urgentes"][1]["category"] == "impressora_scanner"
    assert webcam["protocol"] not in urgentes
    # Número mascarado até no resumo.
    assert resumo["urgentes"][0]["customer_number"] == "55629****0101"


def test_urgentes_mais_antigo_primeiro_dentro_do_mesmo_grupo(monkeypatch):
    """Sem categoria sensível, o mais antigo espera no topo."""
    from datetime import datetime, timedelta

    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)
    store = get_store()
    agora = datetime.now()
    velho = _ticket(store, customer_number="5562900000201", now=agora - timedelta(hours=5))
    novo = _ticket(store, customer_number="5562900000202", now=agora)

    urgentes = client.get("/painel/api/resumo", headers=BASIC).json()["urgentes"]
    assert [u["protocol"] for u in urgentes] == [velho["protocol"], novo["protocol"]]


def test_polling_repetido_nao_quebra_nada(monkeypatch):
    """O painel lê o resumo e a fila a cada 15s: 5 leituras seguidas
    devolvem o mesmo resultado, sem erro e sem duplicar nada."""
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)
    store = get_store()
    _ticket(store)
    resultados = [client.get("/painel/api/resumo", headers=BASIC).json() for _ in range(5)]
    assert all(r == resultados[0] for r in resultados)
    filas = [client.get("/handover", headers=BASIC).json() for _ in range(5)]
    assert all(f["total"] == 1 for f in filas)


def test_lista_mascara_numero_e_detalhe_tem_nome_so_autenticado(monkeypatch):
    """LGPD no painel: a lista nunca mostra número completo nem nome;
    o detalhe (autenticado) mostra os dois."""
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)
    store = get_store()
    ticket = _ticket(store, customer_name="João Silva Teste")
    protocol = ticket["protocol"]

    lista = client.get("/handover", headers=BASIC).json()
    assert lista["items"][0]["customer_number"] == "55629****0001"
    assert "customer_name" not in lista["items"][0]

    detalhe = client.get(f"/handover/{protocol}", headers=BASIC).json()
    assert detalhe["ticket"]["customer_number"] == NUMBER
    assert detalhe["ticket"]["customer_name"] == "João Silva Teste"
    assert client.get(f"/handover/{protocol}").status_code == 401


def test_acoes_do_painel_assumir_e_resolver(monkeypatch):
    """Assumir -> em_atendimento (fila e suporte); resolver -> resolvido
    com resolucao 'tecnico'. Transição inválida -> 409, sem mudar nada."""
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)
    store = get_store()
    ticket = _ticket(store, category="impressora_scanner", message="Impressora offline")
    store.set_diagnostico(ticket["protocol"], equipamento="impressora", suporte_status="aguardando_tecnico")
    protocol = ticket["protocol"]

    assumido = client.post(f"/painel/api/ticket/{protocol}/assumir", headers=BASIC)
    assert assumido.status_code == 200
    assert assumido.json()["ticket"]["status"] == "em_atendimento"
    assert assumido.json()["ticket"]["suporte_status"] == "em_atendimento"

    resolvido = client.post(f"/painel/api/ticket/{protocol}/resolver", headers=BASIC)
    assert resolvido.status_code == 200
    assert resolvido.json()["ticket"]["status"] == "resolvido"
    assert resolvido.json()["ticket"]["resolucao"] == "tecnico"

    # Resolvido não volta para trás.
    assert client.post(f"/painel/api/ticket/{protocol}/assumir", headers=BASIC).status_code == 409
    assert client.post("/painel/api/ticket/20261214-9999/assumir", headers=BASIC).status_code == 404
    assert client.post(f"/painel/api/ticket/{protocol}/assumir").status_code == 401


def test_sessao_remota_pelo_painel_com_basic_auth(monkeypatch):
    """As ações de sessão que já existiam funcionam a partir do painel
    (Basic Auth), sem X-API-Key no JavaScript."""
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)
    store = get_store()
    ticket = _ticket(store, category="impressora_scanner", message="Impressora offline")
    protocol = ticket["protocol"]
    store.offer_remote_session(protocol)

    criada = client.post("/suporte/sessao-remota", json={"protocol": protocol}, headers=BASIC)
    assert criada.status_code == 200
    session_id = criada.json()["session_id"]
    assert criada.json()["remote_status"] == "em_visualizacao"

    aprovada = client.post(f"/suporte/sessao-remota/{session_id}/aprovar",
                           json={"tipo": "controle"}, headers=BASIC)
    assert aprovada.status_code == 200
    assert aprovada.json()["remote_status"] == "em_controle"

    # O dashboard vê a sessão ativa.
    resumo = client.get("/painel/api/resumo", headers=BASIC).json()
    assert resumo["sessoes_remotas_ativas"] == 1

    encerrada = client.post(f"/suporte/sessao-remota/{session_id}/encerrar",
                            json={"motivo": "teste"}, headers=BASIC)
    assert encerrada.json()["remote_status"] == "encerrada"
    assert client.get("/painel/api/resumo", headers=BASIC).json()["sessoes_remotas_ativas"] == 0
