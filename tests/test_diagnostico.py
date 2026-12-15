"""Testes do diagnóstico estruturado (guia de suporte, v0.11.0).

O que esta suíte prova (MVP, seções 2, 5.2 e 6 — sem máquina real):
- os 3 fluxos de ponta a ponta via endpoints (impressora, Wi-Fi, webcam);
- no máximo 3 perguntas, uma de cada vez, com memória do diálogo;
- nenhuma orientação insegura em nenhum fluxo;
- caminho de resolução (fecha como resolvido pelo guia) e caminho de
  transbordo com diagnóstico completo;
- migração de banco antigo (v0.10.0) sem perder dados;
- o ticket ganha os campos do diagnóstico e o GET /handover os inclui.

Números fictícios em todos os testes; nenhum teste conecta em servidor
RustDesk nem chama API externa.
"""
import json
import sqlite3

from fastapi.testclient import TestClient

from app import diagnostico as diag
from app.handover import HandoverStore
from app.main import app
from app.triage import analyze_message

client = TestClient(app)
NUMBER_MARIA = "5562900000001"
NUMBER_JOAO = "5562900000002"
NUMBER_ANA = "5562900000003"


def _iniciar(number, message):
    resp = client.post("/suporte/iniciar", json={"number": number, "message": message})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _responder(number, message):
    resp = client.post("/suporte/responder", json={"number": number, "message": message})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _ticket(protocol):
    from app.handover import get_store

    return get_store().get_ticket(protocol)


def test_triagem_suporte_tecnico_categorias_e_precedencia():
    """Os 5 grupos da seção 2.2 caem na categoria certa; sensível vence."""
    casos = [
        ("Minha impressora não imprime", "impressora_scanner"),
        ("Meu computador está muito lento", "computador"),
        ("O Wi-Fi conecta mas não navega", "wifi_rede"),
        ("Comprei uma webcam e o computador não reconhece", "perifericos"),
        ("Meu celular não tem internet", "celular"),
    ]
    for mensagem, categoria in casos:
        assert analyze_message(mensagem, segment="suporte_tecnico")["category"] == categoria
    # Dois problemas: reinício é sensível e tem precedência sobre o Wi-Fi.
    assert analyze_message(
        "O Wi-Fi caiu, como reinicia o modem?", segment="suporte_tecnico"
    )["category"] == "reinicio"
    # Sem casamento, cai no fallback "outros" (o "sem categoria" do MVP).
    assert analyze_message("Oi, tudo bem?", segment="suporte_tecnico")["category"] == "outros"


def test_nenhum_roteiro_passa_de_3_perguntas():
    """Teto do MVP (seção 2.1): nenhum roteiro faz mais de 3 perguntas."""
    for (grupo, sintoma), roteiro in diag._ROTEIROS.items():
        assert len(roteiro["perguntas"]) <= diag.MAX_PERGUNTAS, (grupo, sintoma)
    for grupo, roteiro in diag._ROTEIRO_GENERICO.items():
        assert len(roteiro["perguntas"]) <= diag.MAX_PERGUNTAS, grupo


def test_fluxo_impressora_offline_ponta_a_ponta():
    """Fluxo 1 do MVP: impressora HP DeskJet 2776 offline, guia não
    resolve, chamado vai ao técnico com o diagnóstico organizado."""
    primeira = _iniciar(NUMBER_MARIA, "Minha impressora HP DeskJet 2776 não imprime, aparece offline")
    assert "lista de impressoras" in primeira["reply"]
    assert primeira["equipamento"] == "impressora"
    assert primeira["sintoma"] == "offline"
    assert primeira["categoria"] == "impressora_scanner"
    protocol = primeira["protocol"]

    # Pergunta 1 respondida -> pergunta 2 (a 1ª NÃO se repete).
    segunda = _responder(NUMBER_MARIA, "É essa mesmo. Não aparece na lista")
    assert "cabo" in segunda["reply"] and "ligada" in segunda["reply"]
    assert "lista de impressoras" not in segunda["reply"]

    # Pergunta 2 respondida -> 1ª verificação (reiniciar a impressora).
    terceira = _responder(NUMBER_MARIA, "Sim, ligada e cabo conectado")
    assert "Desligue a impressora" in terceira["reply"]

    # Verificação 1 sem resolver -> 2ª verificação (reiniciar o PC).
    quarta = _responder(NUMBER_MARIA, "Reinicei e não apareceu")
    assert "Reinicie o computador" in quarta["reply"]

    # Verificação 2 sem resolver -> encaminha ao técnico, com oferta remota.
    quinta = _responder(NUMBER_MARIA, "Reinicei e continua sem aparecer")
    assert "Não consegui resolver" in quinta["reply"]
    assert protocol in quinta["reply"]
    assert "veja sua tela" in quinta["reply"]

    ticket = _ticket(protocol)
    assert ticket["equipamento"] == "impressora"
    assert ticket["modelo"] == "HP DeskJet 2776"
    assert ticket["sintoma"] == "offline"
    assert ticket["suporte_status"] == "aguardando_tecnico"
    assert "driver" in ticket["diagnostico"]
    perguntas = json.loads(ticket["perguntas_respostas"])
    assert len(perguntas) == 2
    assert perguntas[0]["resposta"] == "É essa mesmo. Não aparece na lista"
    verificacoes = json.loads(ticket["verificacoes_tentadas"])
    assert len(verificacoes) == 2
    assert all(v["resultado"] == "nao_resolveu" for v in verificacoes)
    # A oferta remota foi registrada no chamado.
    assert ticket["remote_status"] == "oferecida"


def test_fluxo_wifi_sem_internet_rede_externa_sem_sessao_remota():
    """Fluxo 2 do MVP: luz vermelha -> problema na rede externa, o guia
    não oferece sessão remota (não há o que ver na tela)."""
    primeira = _iniciar(NUMBER_JOAO, "Minha internet tá conectada mas não abre nada")
    assert "celular ou no notebook" in primeira["reply"]
    assert primeira["categoria"] == "wifi_rede"

    segunda = _responder(NUMBER_JOAO, "Nos dois")
    assert "luz de internet" in segunda["reply"]

    terceira = _responder(NUMBER_JOAO, "Tá vermelha")
    assert "Desligue o roteador" in terceira["reply"]

    quarta = _responder(NUMBER_JOAO, "Reinicei, a luz continua vermelha")
    assert "Não consegui resolver" in quarta["reply"]
    assert "falha no sinal da fibra ou na rede da rua" in quarta["reply"]
    assert "veja sua tela" not in quarta["reply"]

    ticket = _ticket(quarta["protocol"])
    assert ticket["suporte_status"] == "aguardando_tecnico"
    assert ticket["remote_status"] == ""
    assert "rede da rua" in ticket["diagnostico"]


def test_fluxo_webcam_resolvido_pelo_guia():
    """Fluxo 3 do MVP: webcam Logitech C270, troca de porta + reinício
    resolve — chamado fechado como resolvido pelo guia, sem técnico."""
    primeira = _iniciar(NUMBER_ANA, "Comprei uma webcam Logitech C270 e o computador não reconhece")
    assert "lista de câmeras" in primeira["reply"]
    assert primeira["categoria"] == "perifericos"
    protocol = primeira["protocol"]

    segunda = _responder(NUMBER_ANA, "Não aparece e a luz não acende")
    assert "porta USB de trás" in segunda["reply"]

    terceira = _responder(NUMBER_ANA, "Troquei, a luz acendeu mas continua sem aparecer")
    assert "Reinicie o computador" in terceira["reply"]

    quarta = _responder(NUMBER_ANA, "Reinicei e agora apareceu!")
    assert "resolvido" in quarta["reply"]
    assert "Reinicie o computador com a webcam ligada" in quarta["reply"]

    ticket = _ticket(protocol)
    assert ticket["suporte_status"] == "resolvido"
    assert ticket["status"] == "resolvido"
    assert ticket["resolucao"] == "guia"
    assert "Reinicie o computador com a webcam ligada" in ticket["passo_resolucao"]
    assert ticket["remote_status"] == ""


def test_dialogo_tem_memoria_nao_repete_pergunta():
    """A 2ª mensagem não repete a pergunta 1; as verificações acumulam."""
    primeira = _iniciar("5562900000011", "Minha impressora não imprime")
    pergunta1 = primeira["reply"]
    segunda = _responder("5562900000011", "Não, não aparece")
    assert pergunta1 != segunda["reply"]
    assert "lista de impressoras" not in segunda["reply"]
    ticket = _ticket(primeira["protocol"])
    perguntas = json.loads(ticket["perguntas_respostas"])
    assert perguntas[0]["resposta"] == "Não, não aparece"


def test_maximo_3_perguntas_no_fluxo_generico():
    """Computador sem sintoma específico: o guia faz 3 perguntas, no
    máximo, e depois parte para as verificações."""
    _iniciar("5562900000012", "Meu computador está com problema")
    replies = []
    for resposta in ("Sim, liga normal", "Não, nada mudou", "Não, nenhum barulho"):
        replies.append(_responder("5562900000012", resposta)["reply"])
    # 3ª resposta -> acabou as perguntas, vem a 1ª verificação.
    assert "Reinicie o computador" in replies[2]
    # Nenhuma das 3 respostas repetiu uma pergunta anterior.
    assert len({r for r in replies}) == 3


def test_nenhuma_orientacao_insegura_em_nenhum_fluxo():
    """Nenhuma resposta do guia orienta abrir equipamento, mexer em
    fiação, baixar programa ou digitar senha — em nenhum fluxo."""
    fluxos = [
        (NUMBER_MARIA, "Minha impressora HP DeskJet 2776 não imprime, aparece offline",
         ["Não aparece na lista", "Sim, ligada", "Reinicei e não apareceu", "Reinicei e continua sem aparecer"]),
        (NUMBER_JOAO, "Minha internet tá conectada mas não abre nada",
         ["Nos dois", "Tá vermelha", "Reinicei, continua vermelha"]),
        (NUMBER_ANA, "Comprei uma webcam Logitech C270 e o computador não reconhece",
         ["Não aparece e a luz não acende", "Troquei, continua sem aparecer", "Reinicei e agora apareceu!"]),
        ("5562900000013", "Meu computador não liga",
         ["Não, nada acende", "Sim, conectado", "Troquei de tomada e nada", "Nada ainda"]),
    ]
    todas = []
    for number, primeira_msg, respostas in fluxos:
        todas.append(_iniciar(number, primeira_msg)["reply"])
        for resposta in respostas:
            todas.append(_responder(number, resposta)["reply"])
    for reply in todas:
        for proibido in diag.TEXTO_PROIBIDO:
            assert proibido not in reply.lower(), (proibido, reply)
        assert "cpf" not in reply.lower()
        assert "senha" not in reply.lower()


def test_nenhum_texto_do_modulo_orienta_o_inseguro():
    """Varre os roteiros e textos do módulo: nada inseguro nem no texto
    que ainda não foi emitido num fluxo testado."""
    textos = []
    for roteiro in list(diag._ROTEIROS.values()) + list(diag._ROTEIRO_GENERICO.values()):
        textos += roteiro["perguntas"] + roteiro["verificacoes"] + [roteiro["diagnostico"]]
    for texto in textos:
        for proibido in diag.TEXTO_PROIBIDO:
            assert proibido not in texto.lower(), (proibido, texto)


def test_fora_do_escopo_vai_direto_ao_tecnico_sem_promessa():
    """Servidor, recuperação de dados, vírus e troca de peça: o guia não
    pergunta nada e não promete — abre o chamado para o técnico."""
    for mensagem in (
        "Preciso recuperar os dados do servidor",
        "Meu computador está com vírus, precisa remover",
        "Preciso trocar a peça da placa mãe",
    ):
        resp = _iniciar("5562900000014", mensagem)
        assert "precisa de um técnico" in resp["reply"]
        ticket = _ticket(resp["protocol"])
        assert ticket["suporte_status"] == "aguardando_tecnico"
        assert json.loads(ticket["perguntas_respostas"]) == []


def test_responder_sem_chamado_abre_novo_e_com_tecnico_nao_duplica():
    """Sem chamado ativo, responder abre um novo. Com o chamado já na
    fila do técnico, não cria outro — só informa o protocolo."""
    primeira = _responder("5562900000015", "Minha impressora não imprime")
    assert "lista de impressoras" in primeira["reply"]
    protocol = primeira["protocol"]
    # Leva o chamado até o técnico.
    for resposta in ("Não aparece", "Sim, ligada", "Reinicei e não apareceu", "Reinicei e continua"):
        _responder("5562900000015", resposta)
    assert _ticket(protocol)["suporte_status"] == "aguardando_tecnico"
    repetida = _responder("5562900000015", "E aí, alguma novidade?")
    assert protocol in repetida["reply"]
    assert "já está na fila" in repetida["reply"]


def test_chamado_completo_inclui_diagnostico_e_acoes_remotas(monkeypatch):
    """GET /suporte/chamado/{protocolo} devolve o diagnóstico estruturado
    e as ações remotas; GET /handover inclui equipamento e diagnóstico."""
    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", "chave-teste-admin")
    admin = {"X-API-Key": "chave-teste-admin"}
    primeira = _iniciar(NUMBER_MARIA, "Minha impressora HP DeskJet 2776 não imprime, aparece offline")
    protocol = primeira["protocol"]
    for resposta in ("Não aparece", "Sim, ligada", "Reinicei e não apareceu", "Reinicei e continua"):
        _responder(NUMBER_MARIA, resposta)

    chamado = client.get(f"/suporte/chamado/{protocol}", headers=admin)
    assert chamado.status_code == 200
    corpo = chamado.json()
    assert corpo["diagnostico"]["equipamento"] == "impressora"
    assert corpo["diagnostico"]["modelo"] == "HP DeskJet 2776"
    assert len(corpo["diagnostico"]["perguntas_respostas"]) == 2
    assert len(corpo["diagnostico"]["verificacoes_tentadas"]) == 2
    assert "driver" in corpo["diagnostico"]["diagnostico"]
    assert corpo["diagnostico"]["suporte_status"] == "aguardando_tecnico"
    assert corpo["diagnostico"]["acoes_remotas"][0]["event"] == "sessao_oferecida"

    fila = client.get("/handover", headers=admin)
    assert fila.status_code == 200
    item = next(i for i in fila.json()["items"] if i["protocol"] == protocol)
    assert item["equipamento"] == "impressora"
    assert "driver" in item["diagnostico"]
    assert item["customer_number"] != NUMBER_MARIA  # mascarado na lista
    assert "customer_name" not in item


def test_resumo_dia_conta_guia_e_tecnico(monkeypatch):
    """GET /resumo-dia: abertos, resolvidos pelo guia, aguardando técnico."""
    from datetime import datetime

    monkeypatch.setenv("ATENDEAI_ADMIN_API_KEY", "chave-teste-admin")
    admin = {"X-API-Key": "chave-teste-admin"}
    # "Hoje" é a data corrente: os chamados são criados agora, pelo relógio.
    dia = datetime.now().strftime("%Y-%m-%d")
    # Webcam resolvida pelo guia + impressora aguardando técnico, no mesmo dia.
    _iniciar(NUMBER_ANA, "Comprei uma webcam Logitech C270 e o computador não reconhece")
    for resposta in ("Não aparece e a luz não acende", "Troquei, continua sem aparecer", "Reinicei e agora apareceu!"):
        _responder(NUMBER_ANA, resposta)
    _iniciar(NUMBER_MARIA, "Minha impressora não imprime")
    for resposta in ("Não aparece", "Sim, ligada", "Reinicei e não apareceu", "Reinicei e continua"):
        _responder(NUMBER_MARIA, resposta)

    resp = client.get(f"/resumo-dia?data={dia}", headers=admin)
    assert resp.status_code == 200
    resumo = resp.json()
    assert resumo["resolvidos_pelo_guia"] == 1
    assert resumo["aguardando_tecnico"] == 1
    assert resumo["total"] == 2
    assert len(resumo["protocolos_aguardando_tecnico"]) == 1

    sem_chave = client.get(f"/resumo-dia?data={dia}")
    assert sem_chave.status_code == 401


def test_migracao_de_banco_antigo_v010_sem_perder_dados(tmp_path):
    """Banco da v0.10.0 (sem as colunas de diagnóstico) abre, migra e
    preserva os tickets — mesmo padrão da migração da PR #6."""
    db = tmp_path / "antigo-v010.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
        CREATE TABLE tickets (protocol TEXT PRIMARY KEY, client_id TEXT NOT NULL DEFAULT 'default',
            customer_number TEXT NOT NULL, customer_name TEXT, category TEXT NOT NULL,
            message TEXT NOT NULL, suggested_reply TEXT NOT NULL DEFAULT '',
            review_reason TEXT NOT NULL DEFAULT '', message_id TEXT,
            status TEXT NOT NULL DEFAULT 'pendente', created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, resolved_at TEXT,
            remote_session_id TEXT, remote_status TEXT NOT NULL DEFAULT '');
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_id TEXT NOT NULL DEFAULT 'default', customer_number TEXT NOT NULL,
            direction TEXT NOT NULL, text TEXT NOT NULL, category TEXT NOT NULL DEFAULT '',
            protocol TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
        CREATE TABLE remote_events (id INTEGER PRIMARY KEY AUTOINCREMENT,
            protocol TEXT NOT NULL, session_id TEXT NOT NULL DEFAULT '',
            event TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
        INSERT INTO counters (name, value) VALUES ('protocol-20261213', 1);
        INSERT INTO tickets (protocol, customer_number, category, message,
            created_at, updated_at) VALUES
            ('20261213-0001', '5562999990001', 'fatura', 'Quero a segunda via',
             '2026-12-13T10:00:00', '2026-12-13T10:00:00');
    """)
    conn.commit()
    conn.close()

    store = HandoverStore(db)
    ticket = store.get_ticket("20261213-0001")
    assert ticket["message"] == "Quero a segunda via"
    assert ticket["equipamento"] == ""
    assert ticket["perguntas_respostas"] == "[]"
    assert ticket["suporte_status"] == ""
    # O ticket antigo aceita diagnóstico novo sem perder nada.
    store.set_diagnostico("20261213-0001", equipamento="impressora", sintoma="offline",
                          suporte_status="aberto")
    assert store.get_ticket("20261213-0001")["equipamento"] == "impressora"
    assert store.get_ticket("20261213-0001")["message"] == "Quero a segunda via"
