"""Persistência da fila de transbordo humano (SQLite, custo zero).

Fase 0 guardava tudo em memória: o protocolo era um contador
(`itertools.count`) que zerava a cada reinício da API e não existia fila
— `human_review_required` era só uma flag no JSON de resposta, sem
ticket, sem histórico e sem painel. Este módulo troca isso por SQLite:

- ``tickets``: um ticket por transbordo, com protocolo sequencial por dia
  (``AAAAMMDD-NNNN``), número do cliente, categoria, mensagem original,
  resposta sugerida, motivo da revisão (``review_reason``, vindo do
  orquestrador — nunca inventado aqui) e status (``pendente`` /
  ``em_atendimento`` / ``resolvido``). O sequencial vive numa tabela de
  contadores, então sobrevive a reinícios e nunca repete um protocolo do
  mesmo dia.
- ``messages``: histórico de mensagens por número (entrada do cliente e
  resposta enviada), para a equipe ver o contexto do ticket.
- ``client_id`` desde o dia 1 em tickets e mensagens: sem ele, o segundo
  cliente misturaria os dados do primeiro (incidente de LGPD). Vem de
  ``ATENDEAI_CLIENT_ID`` ou de ``config/cliente.json``; padrão ``default``.
- Idempotência por ``message_id`` da Evolution: webhook duplicado não
  cria ticket duplicado — o segundo envio devolve o ticket original.
- Sessão remota (RustDesk, v0.10.0): o ticket carrega ``remote_session_id``
  e ``remote_status`` (``oferecida`` / ``em_visualizacao`` / ``em_controle`` /
  ``encerrada`` / ``recusada``) e a tabela ``remote_events`` registra cada
  evento da sessão com hora e autor (oferta, aceite, aprovação de controle,
  aprovação de rede/reinício, encerramento). A sessão nasce sempre em
  visualização; controle, rede e reinício exigem aprovações separadas
  (``app/remote.py``). Nenhuma senha ou código é guardado aqui: o código
  de uso único do RustDesk vive só no cliente RustDesk, nunca no banco.

Protocolo — divergência documentada com o checklist do time: o time
decidiu protocolo global via ``AUTOINCREMENT``; esta PR mantém o formato
``AAAAMMDD-NNNN`` (o protocolo que o cliente recebe por WhatsApp já era
neste formato na v0.6.0 e mudar o formato agora quebraria a mensagem de
transbordo). A garantia que importa — nunca repetir — é a mesma: o
contador é incrementado dentro de uma transação, então dois transbordos
simultâneos nunca recebem o mesmo protocolo, e ele continua de onde
parou depois de um reinício.

Privacidade (LGPD): a listagem da fila (``GET /handover``) NUNCA expõe
o número completo — só a versão mascarada (``55629****1234``) — nem o
nome completo do cliente, que só aparece no detalhe de um ticket, que
também exige a chave de admin (``X-API-Key``). Logs nunca imprimem o
número completo.

Identificação do cliente (regra do call center, 14/12/2026): o ticket
guarda o nome completo em ``customer_name``. Sem nome, a identificação
está pendente (``identification_status``) e a resposta do fluxo sensível
pede o nome; quando o cliente responde com o nome, ele é registrado no
ticket pendente daquele número (``set_customer_name``). Não existe
cadastro de clientes: a validação do número contra o cadastro fica para
o humano (passo futuro, com o CRM).

O caminho do banco vem de ``ATENDEAI_DB_PATH`` (padrão
``data/atendeai.db`` na raiz do repo). A migração para Postgres, quando
houver hospedagem, troca só esta camada: a API e o WhatsApp falam com
as funções daqui, não com o SQLite diretamente.
"""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date, datetime
from pathlib import Path
from threading import Lock

from app.outbox import SCHEMA as OUTBOX_SCHEMA, Outbox

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "atendeai.db"

STATUSES = ("pendente", "em_atendimento", "resolvido")

# Transições válidas de status. Resolver direto da fila é permitido
# (o atendente pode resolver sem assumir antes); voltar para trás, não.
ALLOWED_TRANSITIONS = {
    "pendente": {"pendente", "em_atendimento", "resolvido"},
    "em_atendimento": {"em_atendimento", "resolvido"},
    "resolvido": {"resolvido"},
}

DEFAULT_LIMIT = 50
MAX_LIMIT = 100

# Status do diagnóstico de suporte (v0.11.0). É o ciclo do guia, não o
# da fila: um chamado pode estar "aguardando_tecnico" no suporte e
# "pendente" na fila ao mesmo tempo. "resolvido" aqui pode ser pelo guia
# (resolucao='guia') ou pelo técnico (resolucao='tecnico').
SUPORTE_STATUSES = ("aberto", "aguardando_tecnico", "em_atendimento", "resolvido", "encerrado")

SUPORTE_TRANSITIONS = {
    "": {"aberto"},
    "aberto": {"aberto", "aguardando_tecnico", "resolvido", "encerrado"},
    "aguardando_tecnico": {"aguardando_tecnico", "em_atendimento", "resolvido", "encerrado"},
    "em_atendimento": {"em_atendimento", "resolvido", "encerrado"},
    "resolvido": {"resolvido", "encerrado"},
    "encerrado": set(),
}

# Sessão remota (RustDesk): estados possíveis do ticket. "" (vazio) =
# nenhuma sessão foi oferecida ainda. "aceita" não é um estado: o aceite
# cria a sessão direto em visualização (ver app/remote.py).
REMOTE_STATUSES = ("oferecida", "em_visualizacao", "em_controle", "encerrada", "recusada")

REMOTE_TRANSITIONS = {
    "": {"oferecida"},
    "oferecida": {"em_visualizacao", "recusada"},
    "em_visualizacao": {"em_controle", "encerrada"},
    "em_controle": {"encerrada"},
    "encerrada": set(),
    "recusada": set(),
}

# Eventos da sessão remota, em ordem de acontecimento. "rede"/"reinicio"
# têm pedido e aprovação separados: aprovar o controle NÃO aprova rede
# nem reinício (cada um precisa do seu próprio aceite do cliente).
REMOTE_EVENTS = (
    "sessao_oferecida",
    "sessao_recusada",
    "sessao_aberta",
    "controle_aprovado",
    "rede_solicitada",
    "rede_aprovada",
    "reinicio_solicitado",
    "reinicio_aprovado",
    "sessao_encerrada",
)

# Ações remotas que pedem aprovação específica separada.
REMOTE_ACTIONS = ("rede", "reinicio")

# Nome dos eventos de pedido/aprovação por ação. "rede" é feminino
# (solicitada/aprovada) e "reinicio" é masculino (solicitado/aprovado):
# não dá para montar com f-string única.
REMOTE_ACTION_EVENTS = {
    "rede": ("rede_solicitada", "rede_aprovada"),
    "reinicio": ("reinicio_solicitado", "reinicio_aprovado"),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS counters (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
    protocol TEXT PRIMARY KEY,
    client_id TEXT NOT NULL DEFAULT 'default',
    customer_number TEXT NOT NULL,
    customer_name TEXT,
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    suggested_reply TEXT NOT NULL DEFAULT '',
    review_reason TEXT NOT NULL DEFAULT '',
    message_id TEXT,
    status TEXT NOT NULL DEFAULT 'pendente',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resolved_at TEXT,
    -- Diagnóstico estruturado (v0.11.0): equipamento, modelo, sintoma,
    -- perguntas/respostas e verificações em JSON, diagnóstico final,
    -- ações remotas (espelho de remote_events) e status do suporte
    -- (aberto / aguardando_tecnico / em_atendimento / resolvido /
    -- encerrado — separado do status da fila, que não muda).
    equipamento TEXT NOT NULL DEFAULT '',
    modelo TEXT NOT NULL DEFAULT '',
    sintoma TEXT NOT NULL DEFAULT '',
    perguntas_respostas TEXT NOT NULL DEFAULT '[]',
    verificacoes_tentadas TEXT NOT NULL DEFAULT '[]',
    diagnostico TEXT NOT NULL DEFAULT '',
    acoes_remotas TEXT NOT NULL DEFAULT '[]',
    suporte_status TEXT NOT NULL DEFAULT '',
    resolucao TEXT NOT NULL DEFAULT '',
    passo_resolucao TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id TEXT NOT NULL DEFAULT 'default',
    customer_number TEXT NOT NULL,
    direction TEXT NOT NULL,
    text TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    protocol TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS remote_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    protocol TEXT NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    event TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
-- Eventos de mensagem já processados (idempotência do guia): uma
-- reentrega do webhook (mesmo message_id + cliente) não avança o
-- diálogo. A gravação acontece na mesma transação que a atualização
-- de estado que ela protege (ver create_ticket e set_diagnostico).
CREATE TABLE IF NOT EXISTS processed_events (
    message_id TEXT NOT NULL,
    client_id TEXT NOT NULL DEFAULT 'default',
    protocol TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (message_id, client_id)
);
-- A reserva do webhook precede todos os efeitos. Não usar processed_events
-- para isso: o guia precisa gravar o evento junto com a mudança de etapa.
CREATE TABLE IF NOT EXISTS webhook_deliveries (
    client_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (client_id, message_id)
);
"""

# Índices. Criados DEPOIS da migração: bancos antigos ainda não têm as
# colunas client_id/message_id e o CREATE INDEX falharia antes delas.
_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets (status, created_at);
CREATE INDEX IF NOT EXISTS idx_tickets_client ON tickets (client_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_number ON messages (customer_number, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_client_message
    ON tickets (client_id, message_id) WHERE message_id IS NOT NULL;
DROP INDEX IF EXISTS idx_tickets_message_id;
CREATE INDEX IF NOT EXISTS idx_remote_events_protocol ON remote_events (protocol, created_at);
CREATE INDEX IF NOT EXISTS idx_tickets_session ON tickets (remote_session_id) WHERE remote_session_id IS NOT NULL;
"""

# Colunas acrescentadas depois da v0.7.0 (bancos criados pela PR #6 não
# as têm; o CREATE TABLE IF NOT EXISTS não as criaria). Migração leve:
# acrescenta só o que falta, sem tocar nos dados.
_MIGRATIONS = [
    ("tickets", "client_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("tickets", "review_reason", "TEXT NOT NULL DEFAULT ''"),
    ("tickets", "message_id", "TEXT"),
    ("tickets", "customer_name", "TEXT"),
    ("messages", "client_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("tickets", "remote_session_id", "TEXT"),
    ("tickets", "remote_status", "TEXT NOT NULL DEFAULT ''"),
    # Diagnóstico estruturado (v0.11.0): bancos da v0.10.0 ou anteriores
    # ganham as colunas sem perder tickets.
    ("tickets", "equipamento", "TEXT NOT NULL DEFAULT ''"),
    ("tickets", "modelo", "TEXT NOT NULL DEFAULT ''"),
    ("tickets", "sintoma", "TEXT NOT NULL DEFAULT ''"),
    ("tickets", "perguntas_respostas", "TEXT NOT NULL DEFAULT '[]'"),
    ("tickets", "verificacoes_tentadas", "TEXT NOT NULL DEFAULT '[]'"),
    ("tickets", "diagnostico", "TEXT NOT NULL DEFAULT ''"),
    ("tickets", "acoes_remotas", "TEXT NOT NULL DEFAULT '[]'"),
    ("tickets", "suporte_status", "TEXT NOT NULL DEFAULT ''"),
    ("tickets", "resolucao", "TEXT NOT NULL DEFAULT ''"),
    ("tickets", "passo_resolucao", "TEXT NOT NULL DEFAULT ''"),
    # Teto de reenvio do outbox: marca o descarte sem apagar a linha.
    ("whatsapp_outbox", "failed_at", "REAL"),
]


def _utcnow_iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def mask_number(number: str) -> str:
    """Mascara um número de telefone para exibição na fila.

    ``5562981036811`` -> ``55629****6811`` (5 primeiros + últimos 4).
    Números curtos demais para mascarar com segurança viram só asteriscos.
    """
    digits = "".join(ch for ch in str(number) if ch.isdigit())
    if len(digits) <= 8:
        return "*" * len(digits) if digits else "****"
    return f"{digits[:5]}****{digits[-4:]}"


def public_ticket(ticket: dict) -> dict:
    """Cópia do ticket para a listagem: número mascarado, resto igual.

    O nome completo é dado pessoal: nunca aparece na listagem — só no
    detalhe do ticket, que exige a chave de admin (``X-API-Key``).
    Os campos JSON do diagnóstico vêm como lista/dicionário, não como
    texto, para o painel ler sem parsear.
    """
    masked = dict(ticket)
    masked["customer_number"] = mask_number(ticket["customer_number"])
    masked.pop("customer_name", None)
    for field in ("perguntas_respostas", "verificacoes_tentadas", "acoes_remotas"):
        raw = masked.get(field)
        if isinstance(raw, str):
            try:
                masked[field] = json.loads(raw)
            except ValueError:
                masked[field] = []
    return masked


def diagnostico_publico(ticket: dict) -> dict:
    """Diagnóstico estruturado do ticket, com os JSON já parseados.

    É o que ``GET /suporte/chamado/{protocolo}`` devolve em "diagnostico".
    ``acoes_remotas`` é o espelho dos eventos da sessão (ver
    ``_sync_acoes_remotas``): o técnico vê tudo num só lugar.
    """
    out = {}
    for field in ("equipamento", "modelo", "sintoma", "diagnostico",
                  "suporte_status", "resolucao", "passo_resolucao"):
        out[field] = ticket.get(field) or ""
    for field in ("perguntas_respostas", "verificacoes_tentadas", "acoes_remotas"):
        raw = ticket.get(field)
        if isinstance(raw, str):
            try:
                out[field] = json.loads(raw)
            except ValueError:
                out[field] = []
        elif isinstance(raw, list):
            out[field] = raw
        else:
            out[field] = []
    return out


def identification_status(ticket: dict | None) -> str:
    """'pendente' enquanto o nome completo não foi informado; 'registrada' depois."""
    if not ticket:
        return "pendente"
    return "registrada" if (ticket.get("customer_name") or "").strip() else "pendente"


class EventoDuplicado(ValueError):
    """O evento (message_id) já foi processado para este cliente.

    Levantado quando a gravação do evento e a atualização de estado
    acontecem na mesma transação e o evento já estava registrado:
    nada foi gravado, o chamador deve devolver a resposta atual sem
    avançar o diálogo.
    """


class HandoverStore:
    """Fila de transbordo persistida em SQLite."""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path or os.getenv("ATENDEAI_DB_PATH") or DEFAULT_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self.outbox = Outbox(self._connect)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # O contexto de sqlite3 faz commit/rollback, mas deixa o arquivo
        # aberto. Feche a conexão ao terminar, inclusive no Windows.
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_mode=WAL")
            yield conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA + OUTBOX_SCHEMA)
            for table, column, definition in _MIGRATIONS:
                cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
                if column not in cols:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            # Índices por último: o de message_id precisa da coluna migrada.
            conn.executescript(_INDEXES)

    def next_protocol(self, now: datetime | None = None) -> str:
        """Próximo protocolo do dia, sequencial e persistido.

        O contador é incrementado dentro de uma transação, então dois
        transbordos simultâneos nunca recebem o mesmo protocolo — e o
        número continua de onde parou depois de um reinício.
        """
        now = now or datetime.now()
        key = f"protocol-{now:%Y%m%d}"
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM counters WHERE name = ?", (key,)).fetchone()
            value = (row["value"] if row else 0) + 1
            conn.execute(
                "INSERT INTO counters (name, value) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        return f"{now:%Y%m%d}-{value:04d}"

    def find_ticket_by_message_id(self, message_id: str, client_id: str = "default") -> dict | None:
        """Ticket já criado para este id de mensagem (idempotência)."""
        if not message_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE message_id = ? AND client_id = ?",
                (message_id, client_id),
            ).fetchone()
        return dict(row) if row else None

    def claim_delivery(self, client_id: str, message_id: str) -> bool:
        """Reserva o ID uma vez, inclusive entre processos que compartilham o banco."""
        # Uma única escrita decide a disputa. Também respeita tickets e eventos
        # de diagnóstico que já existiam antes da criação de webhook_deliveries.
        with self._connect() as conn:
            result = conn.execute(
                """INSERT INTO webhook_deliveries (client_id, message_id)
                   SELECT :client, :mid
                   WHERE NOT EXISTS (
                       SELECT 1 FROM processed_events WHERE client_id = :client AND message_id = :mid
                   ) AND NOT EXISTS (
                       SELECT 1 FROM tickets WHERE client_id = :client AND message_id = :mid
                   )
                   ON CONFLICT (client_id, message_id) DO NOTHING""",
                {"client": client_id, "mid": message_id},
            )
            return result.rowcount == 1

    def has_event(self, message_id: str, client_id: str = "default") -> bool:
        """O evento (message_id) já foi processado para este cliente?"""
        if not message_id:
            return False
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_events WHERE message_id = ? AND client_id = ?",
                (message_id, client_id),
            ).fetchone()
        return row is not None

    def create_ticket(
        self,
        *,
        customer_number: str,
        category: str,
        message: str,
        suggested_reply: str = "",
        review_reason: str = "",
        message_id: str | None = None,
        client_id: str = "default",
        customer_name: str | None = None,
        protocol: str | None = None,
        now: datetime | None = None,
    ) -> dict:
        """Cria o ticket — ou devolve o existente se o message_id repetiu.

        Webhook duplicado da Evolution não cria ticket duplicado nem
        queima número de protocolo: a checagem acontece antes de gerar
        um protocolo novo. Sem ``customer_name``, o ticket nasce com a
        identificação pendente (o nome chega na mensagem seguinte).
        """
        if message_id:
            existing = self.find_ticket_by_message_id(message_id, client_id)
            if existing is not None:
                return existing
        protocol = protocol or self.next_protocol(now)
        stamp = _utcnow_iso(now)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO tickets (protocol, client_id, customer_number, customer_name, category, message,"
                " suggested_reply, review_reason, message_id, status, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pendente', ?, ?)",
                (protocol, client_id, customer_number, customer_name, category, message,
                 suggested_reply, review_reason, message_id, stamp, stamp),
            )
            if message_id:
                # Mesmo evento, mesma transação que a criação do ticket:
                # a reentrega encontra o registro em processed_events.
                conn.execute(
                    "INSERT OR IGNORE INTO processed_events (message_id, client_id, protocol, created_at)"
                    " VALUES (?, ?, ?, ?)",
                    (message_id, client_id, protocol, stamp),
                )
        return self.get_ticket(protocol)

    def find_open_ticket_without_name(self, customer_number: str, client_id: str = "default") -> dict | None:
        """Ticket aberto deste número ainda sem nome (identificação pendente).

        É nele que o nome é registrado quando o cliente responde com o
        nome completo — o bot não tem memória de conversa, então o
        número é a chave que liga a resposta ao ticket.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE customer_number = ? AND client_id = ?"
                " AND status IN ('pendente', 'em_atendimento')"
                " AND (customer_name IS NULL OR customer_name = '')"
                " ORDER BY created_at DESC, protocol DESC LIMIT 1",
                (customer_number, client_id),
            ).fetchone()
        return dict(row) if row else None

    def latest_customer_name(self, customer_number: str, client_id: str = "default") -> str | None:
        """Nome já registrado num ticket aberto deste número (ou None).

        Um ticket novo do mesmo número herda o nome: o cliente não é
        perguntado duas vezes no mesmo atendimento.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT customer_name FROM tickets WHERE customer_number = ? AND client_id = ?"
                " AND status IN ('pendente', 'em_atendimento')"
                " AND customer_name IS NOT NULL AND customer_name != ''"
                " ORDER BY created_at DESC, protocol DESC LIMIT 1",
                (customer_number, client_id),
            ).fetchone()
        return row["customer_name"] if row else None

    def set_customer_name(self, protocol: str, name: str, now: datetime | None = None) -> dict | None:
        """Registra o nome completo no ticket. Rejeita o que não é nome."""
        from app.identification import extract_name

        clean = extract_name(name)
        if clean is None:
            raise ValueError(f"nome inválido para identificação: {name!r}")
        if self.get_ticket(protocol) is None:
            return None
        stamp = _utcnow_iso(now)
        with self._connect() as conn:
            conn.execute(
                "UPDATE tickets SET customer_name = ?, updated_at = ? WHERE protocol = ?",
                (clean, stamp, protocol),
            )
        return self.get_ticket(protocol)

    def get_ticket(self, protocol: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tickets WHERE protocol = ?", (protocol,)).fetchone()
        return dict(row) if row else None

    def list_tickets(
        self,
        status: str | None = None,
        client_id: str | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        """Lista tickets com paginação. Devolve (itens, total).

        ``limit`` é travado entre 1 e 100; ``total`` é o total sem
        paginação, para o painel saber quantas páginas existem.
        """
        if status is not None and status not in STATUSES:
            raise ValueError(f"status inválido: {status!r} (esperado um de {STATUSES})")
        limit = max(1, min(int(limit), MAX_LIMIT))
        offset = max(0, int(offset))
        where = []
        params: list = []
        if status is not None:
            where.append("status = ?")
            params.append(status)
        if client_id is not None:
            where.append("client_id = ?")
            params.append(client_id)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        with self._connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM tickets {clause}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM tickets {clause} ORDER BY created_at LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return [dict(row) for row in rows], total

    def list_urgentes(self, categorias_sensiveis, limit: int = 8) -> list[dict]:
        """Casos ativos mais urgentes, ordenados no banco.

        Filtra só a fila ativa (pendente/em_atendimento) e ordena
        TODOS pela categoria sensível, data e protocolo — o limite
        de oito vale só para o resultado já ordenado. Chamados
        fechados ou além da primeira página não escondem um caso
        sensível. Mesma ordem de _ordenar_urgentes (app/main.py).
        """
        sensiveis = sorted(set(categorias_sensiveis))
        placeholders = ", ".join("?" for _ in sensiveis) or "NULL"
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tickets WHERE status IN ('pendente', 'em_atendimento')"
                f" ORDER BY CASE WHEN category IN ({placeholders}) THEN 0 ELSE 1 END,"
                " created_at ASC, protocol ASC LIMIT ?",
                [*sensiveis, max(1, int(limit))],
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Diagnóstico estruturado (v0.11.0) — app/diagnostico.py fala com
    # estes métodos; nada aqui decide o próximo passo do guia.
    # ------------------------------------------------------------------

    _DIAGNOSTICO_FIELDS = (
        "equipamento", "modelo", "sintoma", "perguntas_respostas",
        "verificacoes_tentadas", "diagnostico", "acoes_remotas",
        "suporte_status", "resolucao", "passo_resolucao",
    )
    _DIAGNOSTICO_JSON_FIELDS = ("perguntas_respostas", "verificacoes_tentadas", "acoes_remotas")

    def set_diagnostico(self, protocol: str, *, now: datetime | None = None,
                        event_message_id: str | None = None,
                        event_client_id: str = "default", **campos) -> dict | None:
        """Atualiza os campos do diagnóstico do ticket.

        Listas (perguntas/respostas, verificações, ações remotas) são
        guardadas como JSON; o resto, como texto. Campos não passados
        não mudam. Devolve o ticket atualizado (ou None se não existe).

        ``event_message_id``: quando informado, o evento é registrado
        em processed_events NA MESMA transação da atualização — se o
        evento já estava registrado, levanta EventoDuplicado e nada
        muda (a reentrega não avança o diálogo).
        """
        unknown = set(campos) - set(self._DIAGNOSTICO_FIELDS)
        if unknown:
            raise ValueError(f"campo de diagnóstico inválido: {sorted(unknown)}")
        if self.get_ticket(protocol) is None:
            return None
        sets = []
        params: list = []
        for field, value in campos.items():
            if field in self._DIAGNOSTICO_JSON_FIELDS:
                value = json.dumps(value, ensure_ascii=False)
            sets.append(f"{field} = ?")
            params.append(value)
        stamp = _utcnow_iso(now)
        sets.append("updated_at = ?")
        params.append(stamp)
        params.append(protocol)
        with self._connect() as conn:
            if event_message_id:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO processed_events (message_id, client_id, protocol, created_at)"
                    " VALUES (?, ?, ?, ?)",
                    (event_message_id, event_client_id, protocol, stamp),
                )
                if cur.rowcount == 0:
                    raise EventoDuplicado(f"evento já processado: {event_message_id!r}")
            conn.execute(f"UPDATE tickets SET {', '.join(sets)} WHERE protocol = ?", params)
        return self.get_ticket(protocol)

    def get_diagnostico(self, protocol: str) -> dict | None:
        """Diagnóstico estruturado do ticket (JSON parseado) ou None."""
        ticket = self.get_ticket(protocol)
        if ticket is None:
            return None
        return diagnostico_publico(ticket)

    def update_suporte_status(self, protocol: str, status: str, now: datetime | None = None) -> dict | None:
        """Muda o status do suporte, validando a transição (não volta para trás)."""
        if status not in SUPORTE_STATUSES:
            raise ValueError(f"status de suporte inválido: {status!r} (esperado um de {SUPORTE_STATUSES})")
        current = self.get_ticket(protocol)
        if current is None:
            return None
        current_status = current.get("suporte_status") or ""
        if status not in SUPORTE_TRANSITIONS.get(current_status, set()):
            raise ValueError(
                f"transição de suporte inválida: {current_status!r} -> {status!r}"
            )
        return self.set_diagnostico(protocol, suporte_status=status, now=now)

    def find_active_diagnostico(self, customer_number: str, client_id: str = "default") -> dict | None:
        """Chamado de suporte em andamento deste número (guia ativo).

        Só ``suporte_status='aberto'``: com o chamado já na fila do
        técnico (``aguardando_tecnico``/``em_atendimento``), o diálogo
        não continua — o técnico assume de onde o guia parou.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE customer_number = ? AND client_id = ?"
                " AND suporte_status IN ('aberto', 'aguardando_tecnico', 'em_atendimento')"
                " ORDER BY created_at DESC, protocol DESC LIMIT 1",
                (customer_number, client_id),
            ).fetchone()
        return dict(row) if row else None

    def resumo_dia(self, day: date | None = None) -> dict:
        """Resumo do dia do dono (lado pessoal, só leitura).

        Conta os tickets criados no dia: abertos na fila, aguardando
        técnico, resolvidos pelo guia (sem técnico), em atendimento,
        resolvidos e sessões remotas ativas — com os protocolos de quem
        espera, para o dono abrir e assumir.
        """
        day = day or date.today()
        prefix = day.isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tickets WHERE substr(created_at, 1, 10) = ?",
                (prefix,),
            ).fetchall()
        tickets = [dict(row) for row in rows]
        aguardando = [t for t in tickets if (t.get("suporte_status") or "") == "aguardando_tecnico"]
        return {
            "data": prefix,
            "total": len(tickets),
            "abertos": sum(1 for t in tickets if t["status"] == "pendente"),
            "aguardando_tecnico": len(aguardando),
            "resolvidos_pelo_guia": sum(
                1 for t in tickets
                if (t.get("suporte_status") or "") == "resolvido" and (t.get("resolucao") or "") == "guia"
            ),
            "em_atendimento": sum(1 for t in tickets if t["status"] == "em_atendimento"),
            "resolvidos": sum(1 for t in tickets if t["status"] == "resolvido"),
            "sessoes_remotas_ativas": sum(
                1 for t in tickets
                if (t.get("remote_status") or "") in ("em_visualizacao", "em_controle")
            ),
            "protocolos_aguardando_tecnico": [t["protocol"] for t in aguardando],
            "protocolos_abertos": [t["protocol"] for t in tickets if t["status"] == "pendente"],
        }

    def update_status(self, protocol: str, status: str, now: datetime | None = None) -> dict | None:
        """Muda o status, validando a transição (não volta para trás)."""
        if status not in STATUSES:
            raise ValueError(f"status inválido: {status!r} (esperado um de {STATUSES})")
        current = self.get_ticket(protocol)
        if current is None:
            return None
        if status not in ALLOWED_TRANSITIONS[current["status"]]:
            raise ValueError(
                f"transição inválida: {current['status']!r} -> {status!r}"
            )
        stamp = _utcnow_iso(now)
        resolved_at = stamp if status == "resolvido" else current["resolved_at"]
        with self._connect() as conn:
            conn.execute(
                "UPDATE tickets SET status = ?, updated_at = ?, resolved_at = ?"
                " WHERE protocol = ?",
                (status, stamp, resolved_at, protocol),
            )
        return self.get_ticket(protocol)

    def mudar_status_painel(self, protocol: str, status: str, suporte_status: str, *,
                            resolucao: str | None = None,
                            now: datetime | None = None) -> dict | None:
        """Muda fila + suporte juntas, a partir do painel.

        Valida as DUAS transições antes de gravar e efetiva as
        alterações na mesma transação SQLite: se o guia não admitir
        a transferência nessa etapa (ex.: guia "aberto" não aceita
        "em_atendimento"), levanta ValueError e NADA muda — a fila e
        o guia nunca ficam em estados diferentes. ``resolucao`` (ex.:
        "tecnico") é gravada na mesma transação, quando informada.
        """
        if status not in STATUSES:
            raise ValueError(f"status inválido: {status!r} (esperado um de {STATUSES})")
        current = self.get_ticket(protocol)
        if current is None:
            return None
        if status not in ALLOWED_TRANSITIONS[current["status"]]:
            raise ValueError(
                f"transição inválida: {current['status']!r} -> {status!r}"
            )
        suporte_atual = current.get("suporte_status") or ""
        if suporte_status not in SUPORTE_TRANSITIONS.get(suporte_atual, set()):
            raise ValueError(
                f"transição de suporte inválida: {suporte_atual!r} -> {suporte_status!r}"
            )
        stamp = _utcnow_iso(now)
        resolved_at = stamp if status == "resolvido" else current["resolved_at"]
        with self._connect() as conn:
            conn.execute(
                "UPDATE tickets SET status = ?, updated_at = ?, resolved_at = ?"
                " WHERE protocol = ?",
                (status, stamp, resolved_at, protocol),
            )
            conn.execute(
                "UPDATE tickets SET suporte_status = ?, updated_at = ? WHERE protocol = ?",
                (suporte_status, stamp, protocol),
            )
            if resolucao is not None:
                conn.execute(
                    "UPDATE tickets SET resolucao = ?, updated_at = ? WHERE protocol = ?",
                    (resolucao, stamp, protocol),
                )
        return self.get_ticket(protocol)

    # ------------------------------------------------------------------
    # Sessão remota (RustDesk) — o adaptador (app/remote.py) fala com
    # estes métodos; nada aqui toca em rede nem em senha/código.
    # ------------------------------------------------------------------

    def next_remote_session_id(self, now: datetime | None = None) -> str:
        """Próximo id de sessão remota do dia (``RS-AAAAMMDD-NNNN``).

        Sequencial e persistido como o protocolo: duas sessões nunca
        recebem o mesmo id, e a sequência continua depois de reinício.
        """
        now = now or datetime.now()
        key = f"remote-session-{now:%Y%m%d}"
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM counters WHERE name = ?", (key,)).fetchone()
            value = (row["value"] if row else 0) + 1
            conn.execute(
                "INSERT INTO counters (name, value) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        return f"RS-{now:%Y%m%d}-{value:04d}"

    def _remote_status_of(self, ticket: dict) -> str:
        """Estado remoto normalizado: None (banco antigo) vira ''."""
        return ticket.get("remote_status") or ""

    def _set_remote_status(self, protocol: str, status: str, now: datetime | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE tickets SET remote_status = ?, updated_at = ? WHERE protocol = ?",
                (status, _utcnow_iso(now), protocol),
            )

    def _record_remote_event(
        self,
        conn: sqlite3.Connection,
        *,
        protocol: str,
        session_id: str,
        event: str,
        detail: str = "",
        actor: str = "",
        stamp: str,
    ) -> int:
        if event not in REMOTE_EVENTS:
            raise ValueError(f"evento remoto inválido: {event!r}")
        cur = conn.execute(
            "INSERT INTO remote_events (protocol, session_id, event, detail, actor, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (protocol, session_id, event, detail, actor, stamp),
        )
        return cur.lastrowid

    def _sync_acoes_remotas(self, conn: sqlite3.Connection, protocol: str) -> None:
        """Espelha os eventos da sessão remota na coluna ``acoes_remotas``.

        O chamado carrega as ações remotas junto com o diagnóstico, sem
        o painel precisar juntar duas fontes. Só eventos — nunca código
        ou senha (esses nunca entram no banco).
        """
        rows = conn.execute(
            "SELECT event, detail, actor, created_at FROM remote_events"
            " WHERE protocol = ? ORDER BY created_at, id",
            (protocol,),
        ).fetchall()
        events = [
            {"event": row["event"], "detail": row["detail"], "actor": row["actor"], "created_at": row["created_at"]}
            for row in rows
        ]
        conn.execute(
            "UPDATE tickets SET acoes_remotas = ? WHERE protocol = ?",
            (json.dumps(events, ensure_ascii=False), protocol),
        )

    def _change_remote_status(
        self, ticket: dict, new_status: str, event: str, *, actor: str = "", detail: str = "",
        session_id: str | None = None, now: datetime | None = None,
    ) -> dict:
        """Transição de estado remoto validada + evento registrado.

        Devolve None se o ticket não existe; levanta ValueError se a
        transição não é permitida (ex.: aprovar controle sem sessão em
        visualização, encerrar sessão já encerrada).
        """
        current = self._remote_status_of(ticket)
        if new_status not in REMOTE_TRANSITIONS.get(current, set()):
            raise ValueError(
                f"transição remota inválida: {current!r} -> {new_status!r}"
                f" (protocolo {ticket['protocol']})"
            )
        stamp = _utcnow_iso(now)
        with self._connect() as conn:
            conn.execute(
                "UPDATE tickets SET remote_status = ?, updated_at = ? WHERE protocol = ?",
                (new_status, stamp, ticket["protocol"]),
            )
            if session_id is not None:
                conn.execute(
                    "UPDATE tickets SET remote_session_id = ? WHERE protocol = ?",
                    (session_id, ticket["protocol"]),
                )
            self._record_remote_event(
                conn, protocol=ticket["protocol"],
                session_id=session_id if session_id is not None else (ticket.get("remote_session_id") or ""),
                event=event, detail=detail, actor=actor, stamp=stamp,
            )
            self._sync_acoes_remotas(conn, ticket["protocol"])
        return self.get_ticket(ticket["protocol"])

    def offer_remote_session(self, protocol: str, *, actor: str = "sistema", now: datetime | None = None) -> dict | None:
        """Oferece a sessão remota no ticket (estado -> ``oferecida``).

        Só uma oferta por ticket: oferecer de novo levanta ValueError.
        """
        ticket = self.get_ticket(protocol)
        if ticket is None:
            return None
        return self._change_remote_status(ticket, "oferecida", "sessao_oferecida", actor=actor, now=now)

    def refuse_remote_session(self, protocol: str, *, actor: str = "cliente", now: datetime | None = None) -> dict | None:
        """Cliente recusou a oferta (estado -> ``recusada``)."""
        ticket = self.get_ticket(protocol)
        if ticket is None:
            return None
        return self._change_remote_status(ticket, "recusada", "sessao_recusada", actor=actor, now=now)

    def create_remote_session(self, protocol: str, *, actor: str = "cliente", now: datetime | None = None) -> dict | None:
        """Aceite da oferta: cria a sessão em MODO DE VISUALIZAÇÃO.

        Só a partir de ``oferecida``. A sessão nasce sem controle: o
        técnico só vê a tela; controlar exige aprovação separada.
        """
        ticket = self.get_ticket(protocol)
        if ticket is None:
            return None
        # Valida antes de gerar o id: transição inválida não pode
        # queimar um número da sequência de sessões.
        if self._remote_status_of(ticket) != "oferecida":
            raise ValueError(
                f"transição remota inválida: {self._remote_status_of(ticket)!r} -> 'em_visualizacao'"
                f" (protocolo {protocol})"
            )
        session_id = self.next_remote_session_id(now)
        return self._change_remote_status(
            ticket, "em_visualizacao", "sessao_aberta",
            actor=actor, session_id=session_id, now=now,
        )

    def approve_remote_control(self, protocol: str, *, actor: str = "cliente", now: datetime | None = None) -> dict | None:
        """Aprova o controle de mouse/teclado (estado -> ``em_controle``).

        Só a partir de ``em_visualizacao``. Aprovar o controle NÃO
        aprova alteração de rede nem reinício (cada um tem seu evento).
        """
        ticket = self.get_ticket(protocol)
        if ticket is None:
            return None
        return self._change_remote_status(ticket, "em_controle", "controle_aprovado", actor=actor, now=now)

    def request_remote_action(self, protocol: str, action: str, *, actor: str = "tecnico", detail: str = "", now: datetime | None = None) -> dict | None:
        """Registra o pedido de uma ação remota (rede ou reinício).

        O pedido não autoriza nada: só o aceite do cliente (ver
        ``approve_remote_action``) autoriza. Exige sessão ativa.
        """
        if action not in REMOTE_ACTIONS:
            raise ValueError(f"ação remota inválida: {action!r} (esperado um de {REMOTE_ACTIONS})")
        ticket = self.get_ticket(protocol)
        if ticket is None:
            return None
        if self._remote_status_of(ticket) not in ("em_visualizacao", "em_controle"):
            raise ValueError(
                f"sem sessão remota ativa para pedir {action!r} (protocolo {protocol})"
            )
        stamp = _utcnow_iso(now)
        requested_event = REMOTE_ACTION_EVENTS[action][0]
        with self._connect() as conn:
            event_id = self._record_remote_event(
                conn, protocol=protocol, session_id=ticket.get("remote_session_id") or "",
                event=requested_event, detail=detail, actor=actor, stamp=stamp,
            )
            self._sync_acoes_remotas(conn, protocol)
        return {"id": event_id, "protocol": protocol, "event": requested_event,
                "detail": detail, "actor": actor, "created_at": stamp}

    def approve_remote_action(self, protocol: str, action: str, *, actor: str = "cliente", now: datetime | None = None) -> dict | None:
        """Registra a aprovação do cliente para rede ou reinício.

        Exige sessão ativa. A aprovação é por ação: aprovar o reinício
        não aprova alteração de rede, e vice-versa.
        """
        if action not in REMOTE_ACTIONS:
            raise ValueError(f"ação remota inválida: {action!r} (esperado um de {REMOTE_ACTIONS})")
        ticket = self.get_ticket(protocol)
        if ticket is None:
            return None
        if self._remote_status_of(ticket) not in ("em_visualizacao", "em_controle"):
            raise ValueError(
                f"sem sessão remota ativa para aprovar {action!r} (protocolo {protocol})"
            )
        stamp = _utcnow_iso(now)
        approved_event = REMOTE_ACTION_EVENTS[action][1]
        with self._connect() as conn:
            event_id = self._record_remote_event(
                conn, protocol=protocol, session_id=ticket.get("remote_session_id") or "",
                event=approved_event, detail="", actor=actor, stamp=stamp,
            )
            self._sync_acoes_remotas(conn, protocol)
        return {"id": event_id, "protocol": protocol, "event": approved_event,
                "detail": "", "actor": actor, "created_at": stamp}

    def end_remote_session(self, protocol: str, *, actor: str = "cliente", reason: str = "", now: datetime | None = None) -> dict | None:
        """Encerra a sessão (estado -> ``encerrada``). Terminal."""
        ticket = self.get_ticket(protocol)
        if ticket is None:
            return None
        return self._change_remote_status(
            ticket, "encerrada", "sessao_encerrada", actor=actor, detail=reason, now=now,
        )

    def get_remote_events(self, protocol: str) -> list[dict]:
        """Eventos da sessão remota do ticket, em ordem de acontecimento."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM remote_events WHERE protocol = ? ORDER BY created_at, id",
                (protocol,),
            ).fetchall()
        return [dict(row) for row in rows]

    def find_ticket_by_session_id(self, session_id: str) -> dict | None:
        """Ticket dono de uma sessão remota (id único por dia)."""
        if not session_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE remote_session_id = ?", (session_id,),
            ).fetchone()
        return dict(row) if row else None

    def find_remote_ticket(self, customer_number: str, statuses: tuple[str, ...], client_id: str = "default") -> dict | None:
        """Ticket mais recente do cliente num dos estados remotos dados.

        Usado pelo chat: "SIM" só aceita uma oferta pendente, "ENCERRAR"
        só fecha uma sessão ativa — e sempre do chamado mais recente.
        """
        if not statuses:
            return None
        placeholders = ", ".join("?" for _ in statuses)
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT * FROM tickets WHERE customer_number = ? AND client_id = ?"
                f" AND remote_status IN ({placeholders})"
                " ORDER BY created_at DESC, protocol DESC LIMIT 1",
                (customer_number, client_id, *statuses),
            ).fetchone()
        return dict(row) if row else None

    def latest_ticket(self, customer_number: str, client_id: str = "default") -> dict | None:
        """Ticket mais recente do cliente (qualquer estado)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE customer_number = ? AND client_id = ?"
                " ORDER BY created_at DESC, protocol DESC LIMIT 1",
                (customer_number, client_id),
            ).fetchone()
        return dict(row) if row else None

    def record_exchange(
        self, *, customer_number: str, text: str, reply: str, category: str,
        protocol: str, client_id: str, now: datetime, message_id: str | None = None,
        instance: str = "",
    ) -> int | None:
        """Grava o par de mensagens e, para o webhook, a pendência atomicamente."""
        stamp = _utcnow_iso(now)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if message_id is not None and conn.execute(
                "SELECT 1 FROM whatsapp_outbox WHERE client_id=? AND message_id=?",
                (client_id, message_id),
            ).fetchone():
                return None
            for direction, body in (("in", text), ("out", reply)):
                row = conn.execute(
                    """INSERT INTO messages
                       (client_id, customer_number, direction, text, category, protocol, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (client_id, customer_number, direction, body, category, protocol, stamp),
                )
            reply_id = row.lastrowid
            if message_id is not None:
                self.outbox.enqueue(conn, reply_id, client_id, message_id, instance)
            return reply_id

    def record_message(
        self,
        *,
        customer_number: str,
        direction: str,
        text: str,
        category: str = "",
        protocol: str = "",
        client_id: str = "default",
        now: datetime | None = None,
    ) -> int:
        if direction not in ("in", "out"):
            raise ValueError(f"direction inválida: {direction!r} (esperado 'in' ou 'out')")
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages (client_id, customer_number, direction, text, category,"
                " protocol, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (client_id, customer_number, direction, text, category, protocol, _utcnow_iso(now)),
            )
        return cur.lastrowid

    def list_messages(self, customer_number: str, client_id: str | None = None, limit: int = 50) -> list[dict]:
        """Histórico da conversa: as ``limit`` mensagens MAIS RECENTES,
        em ordem cronológica (o técnico vê a conversa atual ao abrir
        o chamado). O desempate é pelo id — mensagens com o mesmo
        horário mantêm a ordem de chegada."""
        limit = max(1, int(limit))
        with self._connect() as conn:
            if client_id is None:
                rows = conn.execute(
                    "SELECT * FROM (SELECT * FROM messages WHERE customer_number = ?"
                    " ORDER BY created_at DESC, id DESC LIMIT ?)"
                    " ORDER BY created_at ASC, id ASC",
                    (customer_number, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM (SELECT * FROM messages WHERE customer_number = ? AND client_id = ?"
                    " ORDER BY created_at DESC, id DESC LIMIT ?)"
                    " ORDER BY created_at ASC, id ASC",
                    (customer_number, client_id, limit),
                ).fetchall()
        return [dict(row) for row in rows]


_store: HandoverStore | None = None
_store_path: str | None = None
_store_lock = Lock()


def get_store() -> HandoverStore:
    """Store compartilhado da API (recriado se ATENDEAI_DB_PATH mudar)."""
    global _store, _store_path
    path = os.getenv("ATENDEAI_DB_PATH") or str(DEFAULT_DB_PATH)
    with _store_lock:
        if _store is None or _store_path != path:
            _store = HandoverStore(path)
            _store_path = path
        return _store


def reset_store_cache() -> None:
    """Limpa o store em cache (testes)."""
    global _store, _store_path
    with _store_lock:
        _store = None
        _store_path = None
