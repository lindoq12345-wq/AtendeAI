"""Persistência da fila de transbordo humano (SQLite, custo zero).

Fase 0 guardava tudo em memória: o protocolo era um contador
(`itertools.count`) que zerava a cada reinício da API e não existia fila
— `human_review_required` era só uma flag no JSON de resposta, sem
ticket, sem histórico e sem painel. Este módulo troca isso por SQLite:

- ``tickets``: um ticket por transbordo, com protocolo sequencial por dia
  (``AAAAMMDD-NNNN``), número do cliente, categoria, mensagem original,
  resposta sugerida e status (``pendente`` / ``em_atendimento`` /
  ``resolvido``). O sequencial vive numa tabela de contadores, então
  sobrevive a reinícios e nunca repete um protocolo do mesmo dia.
- ``messages``: histórico de mensagens por número (entrada do cliente e
  resposta enviada), para a equipe ver o contexto do ticket.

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

_SCHEMA = """
CREATE TABLE IF NOT EXISTS counters (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
    protocol TEXT PRIMARY KEY,
    customer_number TEXT NOT NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    suggested_reply TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pendente',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_number TEXT NOT NULL,
    direction TEXT NOT NULL,
    text TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    protocol TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets (status, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_number ON messages (customer_number, created_at);
"""


def _utcnow_iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


class HandoverStore:
    """Fila de transbordo persistida em SQLite."""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path or os.getenv("ATENDEAI_DB_PATH") or DEFAULT_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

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

    def create_ticket(
        self,
        *,
        customer_number: str,
        category: str,
        message: str,
        suggested_reply: str = "",
        protocol: str | None = None,
        now: datetime | None = None,
    ) -> dict:
        protocol = protocol or self.next_protocol(now)
        stamp = _utcnow_iso(now)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO tickets (protocol, customer_number, category, message,"
                " suggested_reply, status, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, 'pendente', ?, ?)",
                (protocol, customer_number, category, message, suggested_reply, stamp, stamp),
            )
        return self.get_ticket(protocol)

    def get_ticket(self, protocol: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tickets WHERE protocol = ?", (protocol,)).fetchone()
        return dict(row) if row else None

    def list_tickets(self, status: str | None = None) -> list[dict]:
        if status is not None and status not in STATUSES:
            raise ValueError(f"status inválido: {status!r} (esperado um de {STATUSES})")
        with self._connect() as conn:
            if status is None:
                rows = conn.execute("SELECT * FROM tickets ORDER BY created_at").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tickets WHERE status = ? ORDER BY created_at", (status,)
                ).fetchall()
        return [dict(row) for row in rows]

    def update_status(self, protocol: str, status: str, now: datetime | None = None) -> dict | None:
        if status not in STATUSES:
            raise ValueError(f"status inválido: {status!r} (esperado um de {STATUSES})")
        stamp = _utcnow_iso(now)
        resolved_at = stamp if status == "resolvido" else None
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE tickets SET status = ?, updated_at = ?, resolved_at = ?"
                " WHERE protocol = ?",
                (status, stamp, resolved_at, protocol),
            )
            if cur.rowcount == 0:
                return None
        return self.get_ticket(protocol)

    def record_message(
        self,
        *,
        customer_number: str,
        direction: str,
        text: str,
        category: str = "",
        protocol: str = "",
        now: datetime | None = None,
    ) -> int:
        if direction not in ("in", "out"):
            raise ValueError(f"direction inválida: {direction!r} (esperado 'in' ou 'out')")
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages (customer_number, direction, text, category,"
                " protocol, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (customer_number, direction, text, category, protocol, _utcnow_iso(now)),
            )
        return cur.lastrowid

    def list_messages(self, customer_number: str, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE customer_number = ?"
                " ORDER BY created_at LIMIT ?",
                (customer_number, limit),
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
