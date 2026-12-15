"""Testes do suporte remoto (RustDesk) no chamado.

O que esta suíte prova (MVP de suporte remoto, sem máquina real):
- a sessão nasce em visualização e só controla com aprovação explícita;
- controle, rede e reinício exigem aprovações separadas (aprovar o
  controle NÃO aprova rede nem reinício);
- a oferta só aparece para problema no equipamento do cliente (nunca
  para fatura/pagamento/cancelamento, nem para sintoma de rede externa);
- o cliente aceita (SIM), recusa (NÃO) e encerra (ENCERRAR) pelo chat;
- tudo fica registrado no chamado, com hora e autor, e sobrevive a
  reinício; bancos antigos migram sem perder tickets;
- o bot nunca pede senha nem código em nenhuma mensagem da sessão.

Números fictícios em todos os testes; nenhum teste conecta em servidor
RustDesk (nem o público) nem chama API externa.
"""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import whatsapp
from app.handover import HandoverStore
from app.main import app
from app import remote as remote_module

client = TestClient(app)
DAY = datetime(2026, 12, 14, 10, 0)  # segunda, 10h — dentro do horário comercial
NEXT_DAY = datetime(2026, 12, 15, 10, 0)
ADMIN_KEY = "chave-teste-admin"
ADMIN = {"X-API-Key": ADMIN_KEY}
NUMBER = "5562999990001"


@pytest.fixture(autouse=True)
def chave_admin(monkeypatch):
    """A fila e os endpoints de suporte só existem com chave de admin."""
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)


def _ticket(store, **kw):
    """Ticket de transbordo com padrões de teste (número fictício).

    client_id "loja-exemplo" é o da config padrão do app
    (config/cliente.json): os testes de chat/webhook/API precisam
    encontrar o ticket com o mesmo client_id que o bot usa.
    """
    kw.setdefault("customer_number", NUMBER)
    kw.setdefault("category", "sem_conexao")
    kw.setdefault("message", "internet caiu")
    kw.setdefault("client_id", "loja-exemplo")
    kw.setdefault("now", DAY)
    return store.create_ticket(**kw)


def _ticket_com_oferta(store, **kw):
    ticket = _ticket(store, **kw)
    store.offer_remote_session(ticket["protocol"], now=DAY)
    return store.get_ticket(ticket["protocol"])


def _ticket_com_sessao(store, **kw):
    ticket = _ticket_com_oferta(store, **kw)
    store.create_remote_session(ticket["protocol"], actor="cliente", now=DAY)
    return store.get_ticket(ticket["protocol"])


def _payload(text, number=NUMBER, message_id="MSG1"):
    return {
        "event": "messages.upsert",
        "instance": "atendeai",
        "data": {
            "key": {"remoteJid": f"{number}@s.whatsapp.net", "fromMe": False, "id": message_id},
            "message": {"conversation": text},
            "messageTimestamp": 1733836800,
            "pushName": "Cliente Teste",
        },
    }


def _canned_orchestrator(category="sem_conexao", human=True):
    """Orquestrador fixo para o teste de webhook: categoria elegível
    para sessão remota, com revisão humana (guia não resolveu)."""
    def fake(message, segment=None):
        return {
            "human_review_required": human,
            "suggested_reply": "Vou registrar seu chamado para a equipe técnica.",
            "review_reason": "o guia não resolveu; precisa de técnico.",
            "agents": {"customer": {"category": category}},
        }
    return fake


# ----------------------------------------------------------------------
# Store: campos da sessão, estados e eventos
# ----------------------------------------------------------------------

def test_ticket_novo_nao_tem_sessao(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket(store)
    assert not ticket.get("remote_session_id")
    assert not ticket.get("remote_status")
    assert store.get_remote_events(ticket["protocol"]) == []


def test_oferta_cria_status_e_evento(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket(store)
    offered = store.offer_remote_session(ticket["protocol"], now=DAY)
    assert offered["remote_status"] == "oferecida"
    events = store.get_remote_events(ticket["protocol"])
    assert [e["event"] for e in events] == ["sessao_oferecida"]
    assert events[0]["actor"] == "sistema"
    assert events[0]["created_at"] == "2026-12-14T10:00:00"


def test_oferta_duplicada_rejeitada(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket(store)
    store.offer_remote_session(ticket["protocol"], now=DAY)
    with pytest.raises(ValueError):
        store.offer_remote_session(ticket["protocol"], now=DAY)


def test_aceite_cria_sessao_em_visualizacao(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket_com_oferta(store)
    accepted = store.create_remote_session(ticket["protocol"], actor="cliente", now=DAY)
    assert accepted["remote_session_id"] == "RS-20261214-0001"
    assert accepted["remote_status"] == "em_visualizacao"
    events = store.get_remote_events(ticket["protocol"])
    assert [e["event"] for e in events] == ["sessao_oferecida", "sessao_aberta"]
    assert events[1]["actor"] == "cliente"
    assert events[1]["session_id"] == "RS-20261214-0001"


def test_aceite_sem_oferta_rejeitado_e_nao_queima_id(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket(store)
    with pytest.raises(ValueError):
        store.create_remote_session(ticket["protocol"], now=DAY)
    # A tentativa inválida não queimou número: a próxima sessão é 0001.
    store.offer_remote_session(ticket["protocol"], now=DAY)
    accepted = store.create_remote_session(ticket["protocol"], now=DAY)
    assert accepted["remote_session_id"] == "RS-20261214-0001"


def test_ids_de_sessao_sequenciais_e_sobrevivem_a_reinicio(tmp_path):
    db = tmp_path / "fila.db"
    store = HandoverStore(db)
    t1 = _ticket_com_oferta(store, message="queda 1")
    assert store.create_remote_session(t1["protocol"], now=DAY)["remote_session_id"] == "RS-20261214-0001"
    t2 = _ticket_com_oferta(store, customer_number="5562999990002", message="queda 2")
    assert store.create_remote_session(t2["protocol"], now=DAY)["remote_session_id"] == "RS-20261214-0002"
    # "Reinício": outra instância, mesmo arquivo — continua no 0003.
    store2 = HandoverStore(db)
    t3 = _ticket_com_oferta(store2, customer_number="5562999990003", message="queda 3")
    assert store2.create_remote_session(t3["protocol"], now=DAY)["remote_session_id"] == "RS-20261214-0003"
    assert store2.create_remote_session(_ticket_com_oferta(
        store2, customer_number="5562999990004", message="queda 4")["protocol"], now=NEXT_DAY)["remote_session_id"] == "RS-20261215-0001"


def test_controle_sem_aprovacao_bloqueado(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket(store)
    with pytest.raises(ValueError):
        store.approve_remote_control(ticket["protocol"], now=DAY)
    store.offer_remote_session(ticket["protocol"], now=DAY)
    with pytest.raises(ValueError):
        store.approve_remote_control(ticket["protocol"], now=DAY)
    # Nem a oferta autoriza controle: o estado continua oferecida.
    assert store.get_ticket(ticket["protocol"])["remote_status"] == "oferecida"


def test_aprovacao_controle_muda_para_em_controle(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket_com_sessao(store)
    approved = store.approve_remote_control(ticket["protocol"], actor="cliente", now=DAY)
    assert approved["remote_status"] == "em_controle"
    events = store.get_remote_events(ticket["protocol"])
    assert events[-1]["event"] == "controle_aprovado"
    assert events[-1]["actor"] == "cliente"


def test_aprovar_controle_nao_aprova_rede_nem_reinicio(tmp_path):
    """Aprovar o controle NÃO autoriza rede nem reinício: cada um tem
    seu próprio pedido e sua própria aprovação."""
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket_com_sessao(store)
    store.approve_remote_control(ticket["protocol"], now=DAY)
    events = [e["event"] for e in store.get_remote_events(ticket["protocol"])]
    assert "rede_aprovada" not in events
    assert "reinicio_aprovado" not in events
    # Rede e reinício pedem aprovação própria, uma por uma.
    store.request_remote_action(ticket["protocol"], "rede", actor="tecnico", detail="trocar DNS", now=DAY)
    store.approve_remote_action(ticket["protocol"], "rede", actor="cliente", now=DAY)
    store.request_remote_action(ticket["protocol"], "reinicio", actor="tecnico", detail="reiniciar o PC", now=DAY)
    store.approve_remote_action(ticket["protocol"], "reinicio", actor="cliente", now=DAY)
    events = [e["event"] for e in store.get_remote_events(ticket["protocol"])]
    assert events == [
        "sessao_oferecida", "sessao_aberta", "controle_aprovado",
        "rede_solicitada", "rede_aprovada", "reinicio_solicitado", "reinicio_aprovado",
    ]


def test_pedir_e_aprovar_acao_sem_sessao_ativa_rejeitado(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket(store)
    with pytest.raises(ValueError):
        store.request_remote_action(ticket["protocol"], "rede", now=DAY)
    with pytest.raises(ValueError):
        store.approve_remote_action(ticket["protocol"], "reinicio", now=DAY)
    with pytest.raises(ValueError):
        store.request_remote_action(ticket["protocol"], "formatar", now=DAY)


def test_encerrar_fecha_sessao_e_registra(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket_com_sessao(store)
    ended = store.end_remote_session(ticket["protocol"], actor="cliente", reason="encerrado pelo cliente no chat", now=DAY)
    assert ended["remote_status"] == "encerrada"
    events = store.get_remote_events(ticket["protocol"])
    assert events[-1]["event"] == "sessao_encerrada"
    assert events[-1]["detail"] == "encerrado pelo cliente no chat"
    # Terminal: encerrar de novo e aprovar depois, não.
    with pytest.raises(ValueError):
        store.end_remote_session(ticket["protocol"], now=DAY)
    with pytest.raises(ValueError):
        store.approve_remote_control(ticket["protocol"], now=DAY)


def test_recusa_oferta(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket_com_oferta(store)
    refused = store.refuse_remote_session(ticket["protocol"], actor="cliente", now=DAY)
    assert refused["remote_status"] == "recusada"
    assert [e["event"] for e in store.get_remote_events(ticket["protocol"])] == [
        "sessao_oferecida", "sessao_recusada",
    ]
    with pytest.raises(ValueError):
        store.create_remote_session(ticket["protocol"], now=DAY)


def test_eventos_ordenados_com_ator_e_hora(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = _ticket_com_sessao(store)
    store.approve_remote_control(ticket["protocol"], actor="cliente", now=DAY)
    store.end_remote_session(ticket["protocol"], actor="tecnico", reason="resolvido", now=DAY)
    events = store.get_remote_events(ticket["protocol"])
    assert [e["event"] for e in events] == [
        "sessao_oferecida", "sessao_aberta", "controle_aprovado", "sessao_encerrada",
    ]
    assert all(e["created_at"] and e["actor"] for e in events)
    assert events[-1]["actor"] == "tecnico"


def test_migracao_banco_antigo_sem_colunas_remotas(tmp_path):
    """Banco da v0.7.0 (sem remote_session_id/remote_status e sem a
    tabela remote_events) abre, migra e preserva os tickets."""
    import sqlite3

    db = tmp_path / "antigo.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
        CREATE TABLE tickets (protocol TEXT PRIMARY KEY, client_id TEXT NOT NULL DEFAULT 'default',
            customer_number TEXT NOT NULL, category TEXT NOT NULL, message TEXT NOT NULL,
            suggested_reply TEXT NOT NULL DEFAULT '', review_reason TEXT NOT NULL DEFAULT '',
            message_id TEXT, status TEXT NOT NULL DEFAULT 'pendente',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, resolved_at TEXT);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, client_id TEXT NOT NULL DEFAULT 'default',
            customer_number TEXT NOT NULL, direction TEXT NOT NULL, text TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '', protocol TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
        INSERT INTO tickets VALUES ('20261213-0001', 'default', '5562999990001', 'fatura', 'antiga',
            '', '', NULL, 'pendente', '2026-12-13T09:00:00', '2026-12-13T09:00:00', NULL);
    """)
    conn.commit()
    conn.close()

    store = HandoverStore(db)
    old = store.get_ticket("20261213-0001")
    assert old["message"] == "antiga"
    assert not old.get("remote_session_id")
    assert not old.get("remote_status")
    offered = store.offer_remote_session("20261213-0001", now=DAY)
    assert offered["remote_status"] == "oferecida"
    assert store.get_remote_events("20261213-0001")[0]["event"] == "sessao_oferecida"


def test_latest_ticket_e_busca_por_sessao(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    _ticket(store, message="primeiro", protocol="20261214-0001")
    _ticket(store, message="segundo", protocol="20261214-0002")
    assert store.latest_ticket(NUMBER, "loja-exemplo")["protocol"] == "20261214-0002"
    assert store.latest_ticket("5562999999999", "loja-exemplo") is None
    store.offer_remote_session("20261214-0002", now=DAY)
    store.create_remote_session("20261214-0002", actor="cliente", now=DAY)
    found = store.find_ticket_by_session_id("RS-20261214-0001")
    assert found["protocol"] == "20261214-0002"
    assert store.find_ticket_by_session_id("RS-99999999-9999") is None
    assert store.find_ticket_by_session_id("") is None


# ----------------------------------------------------------------------
# Adaptador: quando oferecer, textos e comandos
# ----------------------------------------------------------------------

def test_should_offer_remote():
    assert remote_module.should_offer_remote("sem_conexao", "internet caiu") is True
    assert remote_module.should_offer_remote("internet_lenta", "travando tudo") is True
    assert remote_module.should_offer_remote("wifi_senha", "quero trocar a senha") is True
    assert remote_module.should_offer_remote("impressora_scanner", "não imprime") is True
    assert remote_module.should_offer_remote("computador", "tela azul") is True
    assert remote_module.should_offer_remote("perifericos", "webcam não reconhecida") is True
    # Rede externa: nada para ver na tela do cliente.
    assert remote_module.should_offer_remote("sem_conexao", "LOS vermelha, sem internet") is False
    assert remote_module.should_offer_remote("sem_conexao", "falha massiva na região") is False
    # Fatura, pagamento e cancelamento: nunca.
    assert remote_module.should_offer_remote("fatura", "segunda via") is False
    assert remote_module.should_offer_remote("contestacao_cobranca", "cobrança errada") is False
    assert remote_module.should_offer_remote("pagamento", "quero pagar") is False
    assert remote_module.should_offer_remote("cancelamento", "quero cancelar") is False
    assert remote_module.should_offer_remote("midia", "[mídia]") is False
    assert remote_module.should_offer_remote("outros", "oi") is False
    assert remote_module.should_offer_remote("", "internet caiu") is False


def test_textos_remotos_nunca_pedem_senha_nem_codigo():
    """Nenhuma mensagem da sessão remota pede senha, CPF ou código:
    o código de uso único do RustDesk nunca passa pelo chat."""
    for text in remote_module.REMOTE_TEXTS:
        lowered = text.lower()
        assert "senha" not in lowered
        assert "cpf" not in lowered
        assert "código" not in lowered
        assert "codigo" not in lowered


def test_maybe_offer_remote_so_uma_vez():
    """maybe_offer_remote usa o store do app (get_store): o ticket
    precisa existir nele — aqui é o banco temporário do teste."""
    from app.handover import get_store

    store = get_store()
    ticket = _ticket(store)
    assert remote_module.maybe_offer_remote(ticket["protocol"], "sem_conexao", "internet caiu", now=DAY) is True
    assert remote_module.maybe_offer_remote(ticket["protocol"], "sem_conexao", "internet caiu", now=DAY) is False
    assert remote_module.maybe_offer_remote(ticket["protocol"], "fatura", "segunda via", now=DAY) is False
    assert remote_module.maybe_offer_remote("20261214-9999", "sem_conexao", "internet caiu", now=DAY) is False


# ----------------------------------------------------------------------
# Chat: SIM / NÃO / ENCERRAR / aprovações
# ----------------------------------------------------------------------

def test_chat_sim_aceita_oferta_e_abre_visualizacao(monkeypatch):
    from app.handover import get_store

    store = get_store()
    ticket = _ticket_com_oferta(store)
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)

    reply = whatsapp.compose_reply(NUMBER, "SIM", now=DAY)
    assert "visualização" in reply
    # A resposta não pede senha: o texto de boas-vindas diz que a loja
    # NUNCA pede senha ("nunca pedimos senha"), e o texto da sessão
    # também não (ver test_textos_remotos_nunca_pedem_senha_nem_codigo).
    assert "digite sua senha" not in reply.lower()
    assert "informe sua senha" not in reply.lower()
    updated = store.get_ticket(ticket["protocol"])
    assert updated["remote_status"] == "em_visualizacao"
    assert updated["remote_session_id"] == "RS-20261214-0001"


def test_chat_autorizo_controle_e_encerrar(monkeypatch):
    from app.handover import get_store

    store = get_store()
    ticket = _ticket_com_sessao(store)
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: True)

    reply = whatsapp.compose_reply(NUMBER, "SIM, AUTORIZO CONTROLE", now=DAY)
    assert "Controle aprovado" in reply
    assert store.get_ticket(ticket["protocol"])["remote_status"] == "em_controle"

    reply = whatsapp.compose_reply(NUMBER, "ENCERRAR", now=DAY)
    assert "encerrada" in reply
    assert store.get_ticket(ticket["protocol"])["remote_status"] == "encerrada"
    events = store.get_remote_events(ticket["protocol"])
    assert [e["event"] for e in events] == [
        "sessao_oferecida", "sessao_aberta", "controle_aprovado", "sessao_encerrada",
    ]


def test_chat_autorizo_reinicio_e_rede_sao_aprovacoes_separadas(monkeypatch):
    from app.handover import get_store

    store = get_store()
    ticket = _ticket_com_sessao(store)
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: True)

    reply = whatsapp.compose_reply(NUMBER, "SIM, AUTORIZO REINICIAR", now=DAY)
    assert "Reinício autorizado" in reply
    reply = whatsapp.compose_reply(NUMBER, "SIM, AUTORIZO REDE", now=DAY)
    assert "Alteração de rede autorizada" in reply
    events = [e["event"] for e in store.get_remote_events(ticket["protocol"])]
    assert events == [
        "sessao_oferecida", "sessao_aberta", "reinicio_aprovado", "rede_aprovada",
    ]
    # O estado não mudou com essas aprovações: continua visualização.
    assert store.get_ticket(ticket["protocol"])["remote_status"] == "em_visualizacao"


def test_chat_controle_sem_sessao_nao_aprova(monkeypatch):
    from app.handover import get_store

    store = get_store()
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: True)
    reply = whatsapp.compose_reply(NUMBER, "SIM, AUTORIZO CONTROLE", now=DAY)
    assert "Controle aprovado" not in reply
    # Sem oferta, o "SIM, AUTORIZO CONTROLE" segue o fluxo normal e
    # pode até criar ticket — mas nenhuma sessão remota existe.
    tickets, total = store.list_tickets()
    assert total >= 0
    assert all(not t.get("remote_session_id") for t in tickets)


def test_chat_nao_recusa_oferta(monkeypatch):
    from app.handover import get_store

    store = get_store()
    ticket = _ticket_com_oferta(store)
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: True)
    reply = whatsapp.compose_reply(NUMBER, "NÃO", now=DAY)
    assert "Sem problema" in reply
    assert store.get_ticket(ticket["protocol"])["remote_status"] == "recusada"
    # O ticket continua na fila para o técnico assumir.
    assert store.get_ticket(ticket["protocol"])["status"] == "pendente"


def test_chat_sim_sem_oferta_nao_cria_sessao(monkeypatch):
    from app.handover import get_store

    store = get_store()
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: True)
    reply = whatsapp.compose_reply(NUMBER, "SIM", now=DAY)
    assert "Quer que um técnico" not in reply
    tickets, _ = store.list_tickets()
    assert all(not t.get("remote_session_id") for t in tickets)


def test_webhook_oferece_sessao_e_sim_abre_visualizacao(monkeypatch):
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)
    monkeypatch.setattr(whatsapp, "run_orchestrator", _canned_orchestrator("sem_conexao", human=True))

    response = client.post("/webhooks/whatsapp", json=_payload("minha internet caiu e já reiniciei tudo", message_id="MSG-OFERTA"))
    assert response.status_code == 200
    assert len(sent) == 1
    assert "Quer que um técnico" in sent[0][1]

    listing = client.get("/handover", headers=ADMIN).json()
    assert listing["total"] == 1
    ticket = listing["items"][0]
    assert ticket["remote_status"] == "oferecida"

    response = client.post("/webhooks/whatsapp", json=_payload("SIM", message_id="MSG-SIM"))
    assert response.status_code == 200
    assert len(sent) == 2
    assert "visualização" in sent[1][1]
    detail = client.get(f"/handover/{ticket['protocol']}", headers=ADMIN).json()
    assert detail["ticket"]["remote_status"] == "em_visualizacao"
    # O id da sessão carrega a data corrente (o webhook usa o relógio).
    assert detail["ticket"]["remote_session_id"] == f"RS-{datetime.now():%Y%m%d}-0001"


def test_webhook_nao_oferece_para_faturamento(monkeypatch):
    """Contestação vai para o humano, mas sem oferta de sessão remota:
    não há nada para ver na tela."""
    monkeypatch.setenv("ATENDEAI_SEGMENT", "provedor")
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)

    response = client.post("/webhooks/whatsapp", json=_payload("fui cobrado a mais na fatura, o valor está errado", message_id="MSG-FATURA"))
    assert response.status_code == 200
    assert len(sent) == 1
    assert "Quer que um técnico" not in sent[0][1]
    listing = client.get("/handover", headers=ADMIN).json()
    assert listing["total"] == 1
    assert listing["items"][0]["category"] == "contestacao_cobranca"
    assert not listing["items"][0].get("remote_status")


def test_webhook_los_vermelha_nao_oferece(monkeypatch):
    """LOS vermelha é sintoma de rede externa: ticket sim, oferta não."""
    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda number, text: sent.append((number, text)) or True)
    monkeypatch.setattr(whatsapp, "run_orchestrator", _canned_orchestrator("sem_conexao", human=True))

    response = client.post("/webhooks/whatsapp", json=_payload("LOS vermelha, sem internet", message_id="MSG-LOS"))
    assert response.status_code == 200
    assert "Quer que um técnico" not in sent[0][1]
    listing = client.get("/handover", headers=ADMIN).json()
    assert listing["total"] == 1
    assert not listing["items"][0].get("remote_status")


# ----------------------------------------------------------------------
# API: endpoints do técnico (com X-API-Key)
# ----------------------------------------------------------------------

def _oferta_via_api(protocol):
    return client.post("/suporte/sessao-remota", json={"protocol": protocol}, headers=ADMIN)


def test_api_sessao_exige_chave():
    assert client.post("/suporte/sessao-remota", json={"protocol": "20261214-0001"}).status_code == 401
    assert client.post("/suporte/sessao-remota/RS-20261214-0001/aprovar", json={"tipo": "controle"}).status_code == 401
    assert client.post("/suporte/sessao-remota/RS-20261214-0001/encerrar", json={}).status_code == 401
    assert client.get("/suporte/chamado/20261214-0001").status_code == 401


def test_api_criar_sessao(tmp_path):
    from app.handover import get_store

    store = get_store()
    ticket = _ticket_com_oferta(store)
    assert client.post("/suporte/sessao-remota", json={"protocol": "20261214-9999"}, headers=ADMIN).status_code == 404

    created = _oferta_via_api(ticket["protocol"])
    assert created.status_code == 200
    body = created.json()
    # O id da sessão carrega a data corrente (a API usa o relógio).
    assert body["session_id"] == f"RS-{datetime.now():%Y%m%d}-0001"
    assert body["remote_status"] == "em_visualizacao"
    assert [e["event"] for e in body["events"]] == ["sessao_oferecida", "sessao_aberta"]
    # Criar de novo: já há sessão ativa.
    assert _oferta_via_api(ticket["protocol"]).status_code == 409


def test_api_criar_sessao_sem_oferta_rejeitado(tmp_path):
    from app.handover import get_store

    store = get_store()
    ticket = _ticket(store)
    assert _oferta_via_api(ticket["protocol"]).status_code == 409


def test_api_aprovar_controle_rede_reinicio(tmp_path):
    from app.handover import get_store

    store = get_store()
    ticket = _ticket_com_oferta(store)
    session_id = _oferta_via_api(ticket["protocol"]).json()["session_id"]

    approved = client.post(f"/suporte/sessao-remota/{session_id}/aprovar", json={"tipo": "controle"}, headers=ADMIN)
    assert approved.status_code == 200
    assert approved.json()["remote_status"] == "em_controle"

    network = client.post(f"/suporte/sessao-remota/{session_id}/aprovar", json={"tipo": "rede"}, headers=ADMIN)
    assert network.status_code == 200
    assert network.json()["remote_status"] == "em_controle"  # aprovar rede não muda o estado
    restart = client.post(f"/suporte/sessao-remota/{session_id}/aprovar", json={"tipo": "reinicio"}, headers=ADMIN)
    assert restart.status_code == 200
    events = [e["event"] for e in restart.json()["events"]]
    assert events == [
        "sessao_oferecida", "sessao_aberta", "controle_aprovado", "rede_aprovada", "reinicio_aprovado",
    ]

    assert client.post(f"/suporte/sessao-remota/{session_id}/aprovar", json={"tipo": "formatar"}, headers=ADMIN).status_code == 422
    assert client.post("/suporte/sessao-remota/RS-20261214-9999/aprovar", json={"tipo": "controle"}, headers=ADMIN).status_code == 404


def test_api_aprovar_controle_sem_sessao_ativa(tmp_path):
    from app.handover import get_store

    store = get_store()
    ticket = _ticket_com_oferta(store)
    # Oferta pendente, sessão ainda não criada: aprovar controle é 409.
    assert client.post("/suporte/sessao-remota/RS-20261214-0001/aprovar", json={"tipo": "controle"}, headers=ADMIN).status_code == 404
    session_id = _oferta_via_api(ticket["protocol"]).json()["session_id"]
    ended = client.post(f"/suporte/sessao-remota/{session_id}/encerrar", json={"motivo": "teste"}, headers=ADMIN)
    assert ended.status_code == 200
    assert client.post(f"/suporte/sessao-remota/{session_id}/aprovar", json={"tipo": "controle"}, headers=ADMIN).status_code == 409


def test_api_encerrar(tmp_path):
    from app.handover import get_store

    store = get_store()
    ticket = _ticket_com_oferta(store)
    session_id = _oferta_via_api(ticket["protocol"]).json()["session_id"]
    ended = client.post(f"/suporte/sessao-remota/{session_id}/encerrar", json={"motivo": "resolvido"}, headers=ADMIN)
    assert ended.status_code == 200
    assert ended.json()["remote_status"] == "encerrada"
    assert ended.json()["events"][-1]["event"] == "sessao_encerrada"
    assert ended.json()["events"][-1]["detail"] == "resolvido"
    assert client.post(f"/suporte/sessao-remota/{session_id}/encerrar", json={}, headers=ADMIN).status_code == 409
    assert client.post("/suporte/sessao-remota/RS-20261214-9999/encerrar", json={}, headers=ADMIN).status_code == 404


def test_api_chamado_detalhe(tmp_path):
    from app.handover import get_store

    store = get_store()
    ticket = _ticket_com_sessao(store)
    detail = client.get(f"/suporte/chamado/{ticket['protocol']}", headers=ADMIN)
    assert detail.status_code == 200
    body = detail.json()
    assert body["ticket"]["protocol"] == ticket["protocol"]
    assert body["ticket"]["remote_session_id"] == "RS-20261214-0001"
    assert [e["event"] for e in body["remote_events"]] == ["sessao_oferecida", "sessao_aberta"]
    assert client.get("/suporte/chamado/20261214-9999", headers=ADMIN).status_code == 404
