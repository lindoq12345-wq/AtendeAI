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

import os
import sqlite3
from datetime import datetime
from pathlib import Path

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
    resolved_at TEXT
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
"""

# Índices. Criados DEPOIS da migração: bancos antigos ainda não têm as
# colunas client_id/message_id e o CREATE INDEX falharia antes delas.
_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets (status, created_at);
CREATE INDEX IF NOT EXISTS idx_tickets_client ON tickets (client_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_number ON messages (customer_number, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_message_id ON tickets (message_id) WHERE message_id IS NOT NULL;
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
    """
    masked = dict(ticket)
    masked["customer_number"] = mask_number(ticket["customer_number"])
    masked.pop("customer_name", None)
    return masked


def identification_status(ticket: dict | None) -> str:
    """'pendente' enquanto o nome completo não foi informado; 'registrada' depois."""
    if not ticket:
        return "pendente"
    return "registrada" if (ticket.get("customer_name") or "").strip() else "pendente"


class HandoverStore:
    """Fila de transbordo persistida em SQLite."""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path or os.getenv("ATENDEAI_DB_PATH") or DEFAULT_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        # WAL + espera: dois webhooks simultâneos não se atropelam e o
        # banco não trava o atendimento quando há escrita concorrente.
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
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
        with self._connect() as conn:
            if client_id is None:
                rows = conn.execute(
                    "SELECT * FROM messages WHERE customer_number = ?"
                    " ORDER BY created_at LIMIT ?",
                    (customer_number, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM messages WHERE customer_number = ? AND client_id = ?"
                    " ORDER BY created_at LIMIT ?",
                    (customer_number, client_id, limit),
                ).fetchall()
        return [dict(row) for row in rows]


_store: HandoverStore | None = None
_store_path: str | None = None


def get_store() -> HandoverStore:
    """Store compartilhado da API (recriado se ATENDEAI_DB_PATH mudar)."""
    global _store, _store_path
    path = os.getenv("ATENDEAI_DB_PATH") or str(DEFAULT_DB_PATH)
    if _store is None or _store_path != path:
        _store = HandoverStore(path)
        _store_path = path
    return _store


def reset_store_cache() -> None:
    """Limpa o store em cache (testes)."""
    global _store, _store_path
    _store = None
    _store_path = None
