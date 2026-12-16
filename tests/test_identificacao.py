"""Identificação do cliente (regra do call center, dada pelo Lindoq em 14/12/2026).

Para ser identificado, o cliente precisa do CPF OU do telefone
cadastrado, COM NOME COMPLETO. No WhatsApp o bot já tem o número —
esse é o telefone cadastrado. O bot pede o nome completo e registra no
ticket. O bot NUNCA pede CPF no chat (o CPF só o atendente humano pede,
por ligação). Não existe cadastro de clientes: a validação do número
contra o cadastro fica para o humano (passo futuro, com o CRM).
"""
import sqlite3
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import app.whatsapp as whatsapp
from app.agents.orchestrator import run_orchestrator
from app.client_config import load_client_config
from app.handover import HandoverStore, get_store, identification_status, public_ticket
from app.identification import IDENTIFICATION_REQUEST, extract_name
from app.main import app

SEGMENT = "provedor"
BUSINESS_TIME = datetime(2026, 12, 11, 10, 0)  # sexta, 10h
NUMBER = "5562900000000"
OTHER_NUMBER = "5562911111111"
ADMIN_KEY = "chave-teste-admin"
ADMIN = {"X-API-Key": ADMIN_KEY}

client = TestClient(app)


@pytest.fixture(autouse=True)
def chave_admin(monkeypatch):
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", ADMIN_KEY)


def _config():
    config = load_client_config(path="/nonexistent/cliente.json")
    config["segment"] = SEGMENT
    config["business_name"] = "Provedor Exemplo"
    return config


def _reply(number, text, now=BUSINESS_TIME):
    return whatsapp.compose_reply(number, text, now=now, config=_config())


def _only_ticket():
    tickets, total = get_store().list_tickets()
    assert total == 1
    return tickets[0]


# (a) Fluxo sensível pede o nome completo na resposta.
@pytest.mark.parametrize(
    "phrase",
    [
        "Quero negociar minha fatura",
        "Minha fatura veio errada",
        "Quero a segunda via da minha fatura",
        "Quero trocar a senha do Wi-Fi",
    ],
)
def test_fluxo_sensivel_pede_nome_completo(phrase):
    reply = _reply(NUMBER, phrase)
    assert "nome completo" in reply
    assert IDENTIFICATION_REQUEST in reply
    assert "cpf" not in reply.lower()


def test_fluxo_nao_sensivel_nao_pede_nome():
    # LOS e APN resolvem pela FAQ e não pedem identificação.
    assert "nome completo" not in _reply(NUMBER, "A luz LOS tá vermelha")
    assert "nome completo" not in _reply(NUMBER, "Configurar APN")


# (d) Ticket sem nome nasce com identificação pendente.
def test_ticket_sem_nome_nasce_com_identificacao_pendente(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = store.create_ticket(customer_number=NUMBER, category="negociacao_fatura",
                                 message="Quero negociar minha fatura", now=BUSINESS_TIME)
    assert ticket["customer_name"] is None
    assert identification_status(ticket) == "pendente"


def test_ticket_com_nome_nasce_identificado(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = store.create_ticket(customer_number=NUMBER, category="negociacao_fatura",
                                 message="Quero negociar minha fatura",
                                 customer_name="Maria da Silva", now=BUSINESS_TIME)
    assert ticket["customer_name"] == "Maria da Silva"
    assert identification_status(ticket) == "registrada"


# (e) Nome informado depois é registrado no ticket.
def test_nome_informado_depois_e_registrado_no_ticket():
    reply = _reply(NUMBER, "Quero negociar minha fatura")
    assert "protocolo 20261211-" in reply
    ticket = _only_ticket()
    assert ticket["category"] == "negociacao_fatura"
    assert ticket["customer_name"] is None
    assert identification_status(ticket) == "pendente"

    confirm = _reply(NUMBER, "Maria da Silva")
    assert "Registrei seu nome completo" in confirm
    assert ticket["protocol"] in confirm
    assert "Obrigado, Maria!" in confirm

    ticket = _only_ticket()
    assert ticket["customer_name"] == "Maria da Silva"
    assert identification_status(ticket) == "registrada"


def test_nome_nao_e_extraido_sem_pedido_explicito():
    reply = _reply(NUMBER, "Maria da Silva")
    assert "Registrei seu nome completo" not in reply
    ticket = _only_ticket()
    assert ticket["customer_name"] is None


def test_nome_com_prefixo_meu_nome_e_registrado():
    _reply(NUMBER, "Quero negociar minha fatura")
    _reply(NUMBER, "Meu nome é João Pedro Santos")
    assert _only_ticket()["customer_name"] == "João Pedro Santos"


def test_depois_de_identificado_nao_pede_nome_de_novo():
    _reply(NUMBER, "Quero negociar minha fatura")
    _reply(NUMBER, "Maria da Silva")
    second = _reply(NUMBER, "Minha fatura veio errada")
    assert "nome completo" not in second
    tickets, total = get_store().list_tickets()
    assert total == 2
    # O ticket novo herdou o nome do ticket aberto do mesmo número.
    assert all(t["customer_name"] == "Maria da Silva" for t in tickets)


def test_saudacao_e_primeiro_nome_so_nao_viram_identificacao():
    _reply(NUMBER, "Quero negociar minha fatura")
    _reply(NUMBER, "bom dia")
    _reply(NUMBER, "Ana")
    tickets, _ = get_store().list_tickets()
    # "bom dia" e "Ana" viram tickets de "outros" (comportamento normal
    # para mensagem não reconhecida) — mas nenhum registra nome.
    assert all(t["customer_name"] is None for t in tickets)
    assert all(identification_status(t) == "pendente" for t in tickets)


def test_nome_sem_ticket_aberto_fica_no_historico_sem_criar_ticket():
    # 2ª via responde pela FAQ, sem ticket: o nome é anotado na conversa.
    reply = _reply(NUMBER, "Quero a segunda via da minha fatura")
    assert "nome completo" in reply
    ack = _reply(NUMBER, "Maria da Silva")
    assert "Anotei seu nome aqui na conversa" in ack
    _, total = get_store().list_tickets()
    assert total == 0
    history = get_store().list_messages(NUMBER)
    assert any("Maria da Silva" in m["text"] for m in history)


# (b) Ticket guarda nome + número mascarado na lista; nome só no detalhe.
def test_listagem_mascara_numero_e_nunca_mostra_nome():
    _reply(NUMBER, "Quero negociar minha fatura")
    _reply(NUMBER, "Maria da Silva")
    ticket = _only_ticket()

    listed = public_ticket(ticket)
    assert listed["customer_number"] == "55629****0000"
    assert "customer_name" not in listed

    listing = client.get("/handover", headers=ADMIN)
    assert listing.status_code == 200
    item = listing.json()["items"][0]
    assert item["customer_number"] == "55629****0000"
    assert "customer_name" not in item
    assert "Maria da Silva" not in listing.text

    detail = client.get(f"/handover/{ticket['protocol']}", headers=ADMIN)
    assert detail.status_code == 200
    assert detail.json()["ticket"]["customer_number"] == NUMBER
    assert detail.json()["ticket"]["customer_name"] == "Maria da Silva"


def test_migracao_de_banco_antigo_acrescenta_customer_name(tmp_path):
    """Banco criado pelo esquema original da PR #6 (sem customer_name)
    abre, migra e preserva os tickets."""
    db = tmp_path / "antigo.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
        CREATE TABLE tickets (protocol TEXT PRIMARY KEY, customer_number TEXT NOT NULL,
            category TEXT NOT NULL, message TEXT NOT NULL,
            suggested_reply TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pendente',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, resolved_at TEXT);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, customer_number TEXT NOT NULL,
            direction TEXT NOT NULL, text TEXT NOT NULL, category TEXT NOT NULL DEFAULT '',
            protocol TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
        INSERT INTO tickets VALUES ('20261213-0002', '5562999990001', 'fatura', 'antiga',
            '', 'pendente', '2026-12-13T09:00:00', '2026-12-13T09:00:00', NULL);
    """)
    conn.commit()
    conn.close()

    store = HandoverStore(db)
    old = store.get_ticket("20261213-0002")
    assert old["message"] == "antiga"
    assert old["customer_name"] is None
    assert identification_status(old) == "pendente"
    store.set_customer_name("20261213-0002", "Maria da Silva")
    assert store.get_ticket("20261213-0002")["customer_name"] == "Maria da Silva"
    new = store.create_ticket(customer_number="5562999990002", category="sinal",
                              message="nova", customer_name="João Pedro Santos", now=BUSINESS_TIME)
    assert new["customer_name"] == "João Pedro Santos"
    _, total = store.list_tickets()
    assert total == 2


def test_set_customer_name_rejeita_o_que_nao_e_nome(tmp_path):
    store = HandoverStore(tmp_path / "fila.db")
    ticket = store.create_ticket(customer_number=NUMBER, category="fatura",
                                 message="segunda via", now=BUSINESS_TIME)
    for bad in ["Ana", "bom dia", "12345", "Maria Silva 123", ""]:
        with pytest.raises(ValueError):
            store.set_customer_name(ticket["protocol"], bad)
    assert store.get_ticket(ticket["protocol"])["customer_name"] is None


# (c) Nenhuma resposta pede CPF — varredura em todas as respostas do provedor.
def test_nenhuma_resposta_do_provedor_pede_cpf():
    phrases = [
        "Quero negociar minha fatura", "Tem desconto?", "Posso parcelar?",
        "Minha fatura veio errada", "Quero contestar essa cobrança",
        "Cobraram um valor que não é meu", "Quero a segunda via da minha fatura",
        "Minha fatura não chegou", "Perdi o boleto",
        "Quero trocar a senha do Wi-Fi", "Como configuro o Wi-Fi?",
        "A luz LOS tá vermelha", "Sem internet, LOS vermelho",
        "Como reinicia o modem?", "Configurar APN", "Meu celular não tem internet",
        "Quero agendar uma visita técnica", "Minha internet está muito lenta",
        "Meu pagamento falhou", "Quero cancelar",
    ]
    forbidden_requests = ["informe seu cpf", "digite seu cpf", "qual seu cpf",
                          "me passe seu cpf", "meu cpf", "seu cpf"]
    for phrase in phrases:
        reply = _reply(NUMBER, phrase)
        assert "cpf" not in reply.lower(), phrase
        for req in forbidden_requests:
            assert req not in reply.lower(), phrase
    # As respostas do ciclo de identificação também não pedem CPF.
    _reply(OTHER_NUMBER, "Quero negociar minha fatura")
    confirm = _reply(OTHER_NUMBER, "Maria da Silva")
    assert "cpf" not in confirm.lower()
    assert "cpf" not in IDENTIFICATION_REQUEST.lower()


def test_extract_name_regras():
    assert extract_name("Maria da Silva") == "Maria da Silva"
    assert extract_name("  joão pedro santos ") == "João Pedro Santos"
    assert extract_name("Meu nome é Maria da Silva") == "Maria da Silva"
    assert extract_name("Sou o Carlos Eduardo") == "Carlos Eduardo"
    assert extract_name("Ana") is None
    assert extract_name("bom dia") is None
    assert extract_name("obrigado") is None
    assert extract_name("Maria Silva 123") is None
    # "Quero negociar minha fatura" passa no formato de nome — e é por
    # isso que o guarda vive no compose_reply: lá, a triagem classifica
    # a mensagem antes (categoria != "outros") e ela nunca vira nome.
    assert extract_name("Quero negociar minha fatura") == "Quero Negociar Minha Fatura"


def test_orquestrador_versao_0_9_0():
    assert run_orchestrator("Quero negociar minha fatura", segment=SEGMENT)["version"] == "0.11.0"
