"""Fila de saída do WhatsApp. O corpo original permanece em messages.

Os horários são segundos Unix. A reserva de uma tentativa e a baixa usam
transações curtas e independentes. Nenhuma delas mantém o SQLite travado
durante o envio pelo conector.
"""
import logging
import sqlite3
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from contextvars import ContextVar
from dataclasses import dataclass

logger = logging.getLogger("atendeai.outbox")
# A mesma referência local acompanha o primeiro envio e os reenvios.
# O transporte continua recebendo apenas o destino e o texto.
current_reply_id: ContextVar[int | None] = ContextVar("atendeai_reply_id", default=None)
LEASE_SECONDS = 90
MAX_DELAY_SECONDS = 60
# Teto de reenvio: erro permanente (4xx — a Meta não vai aceitar a
# mensagem, não importa quantas vezes se tente) desiste cedo; erro
# transitório (5xx, queda de rede, timeout, sem confirmação) insiste
# mais, com o backoff de sempre. Sem teto, uma recusa 400/131030
# ficava sendo reenviada a cada minuto para sempre.
MAX_PERMANENT_ATTEMPTS = 3
MAX_TRANSIENT_ATTEMPTS = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS whatsapp_outbox (
    reply_id INTEGER PRIMARY KEY REFERENCES messages(id),
    client_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    instance TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending','sending','sent')),
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    due_at REAL,
    sent_at REAL,
    failed_at REAL,
    UNIQUE (client_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_whatsapp_due
    ON whatsapp_outbox (client_id, instance, due_at, reply_id) WHERE due_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS whatsapp_attempts (
    reply_id INTEGER NOT NULL REFERENCES whatsapp_outbox(reply_id),
    attempt INTEGER NOT NULL,
    started_at REAL NOT NULL,
    finished_at REAL,
    outcome TEXT NOT NULL CHECK (outcome IN ('sending','failed','sent','interrupted')),
    error_type TEXT,
    PRIMARY KEY (reply_id, attempt)
);
"""


@dataclass(frozen=True)
class Attempt:
    reply_id: int
    attempt: int
    number: str
    text: str


def _is_permanent_error(error: str | None) -> bool:
    """Erro 4xx do HTTP: a recusa é definitiva, reenviar não resolve.

    O `error_type` guardado em `send_one` já traz o status junto ao
    nome da classe (`HTTPStatusError:400`). Qualquer outro erro — 5xx,
    queda de conexão, timeout, sem confirmação — é transitório.
    """
    if error is None or not error.startswith("HTTPStatusError:"):
        return False
    try:
        status = int(error.split(":", 1)[1])
    except ValueError:
        return False
    return 400 <= status < 500


def _max_attempts_for(error: str | None) -> int:
    return MAX_PERMANENT_ATTEMPTS if _is_permanent_error(error) else MAX_TRANSIENT_ATTEMPTS


def _discarded(attempt: int, error: str | None) -> bool:
    """True quando a tentativa atingiu o teto da classe do erro."""
    return error is not None and attempt >= _max_attempts_for(error)


class Outbox:
    def __init__(self, connect: Callable[[], AbstractContextManager[sqlite3.Connection]]):
        self._connect = connect

    @staticmethod
    def enqueue(conn: sqlite3.Connection, reply_id: int, client_id: str, message_id: str, instance: str) -> None:
        """Usa a mesma transação que grava a entrada e a resposta."""
        now = time.time()
        conn.execute(
            """INSERT INTO whatsapp_outbox
               (reply_id, client_id, message_id, instance, state, created_at, due_at)
               VALUES (?, ?, ?, ?, 'pending', ?, ?)""",
            (reply_id, client_id, message_id, instance, now, now),
        )

    def claim(self, client_id: str, instance: str, reply_id: int | None = None) -> Attempt | None:
        """Reserva uma resposta vencida, inclusive após queda de outro processo."""
        with self._connect() as conn:
            if reply_id is None:
                # Com a fila vazia, o monitor não precisa de bloqueio de escrita.
                row = conn.execute(
                    """SELECT reply_id FROM whatsapp_outbox
                       WHERE client_id=? AND instance=? AND due_at <= ?
                       ORDER BY due_at, reply_id LIMIT 1""",
                    (client_id, instance, time.time()),
                ).fetchone()
                if row is None:
                    return None
                reply_id = row["reply_id"]

            conn.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = conn.execute(
                """SELECT q.state, q.attempts, m.customer_number, m.text
                   FROM whatsapp_outbox AS q JOIN messages AS m ON m.id=q.reply_id
                   WHERE q.reply_id=? AND q.client_id=? AND q.instance=? AND q.due_at <= ?
                     AND m.client_id=q.client_id AND m.direction='out'""",
                (reply_id, client_id, instance, now),
            ).fetchone()
            if row is None:
                return None
            if row["state"] == "sending":
                conn.execute(
                    """UPDATE whatsapp_attempts SET outcome='interrupted', finished_at=?
                       WHERE reply_id=? AND attempt=? AND outcome='sending'""",
                    (now, reply_id, row["attempts"]),
                )
            attempt = row["attempts"] + 1
            conn.execute(
                """UPDATE whatsapp_outbox SET state='sending', attempts=?, due_at=?
                   WHERE reply_id=?""",
                (attempt, now + LEASE_SECONDS, reply_id),
            )
            conn.execute(
                """INSERT INTO whatsapp_attempts (reply_id, attempt, started_at, outcome)
                   VALUES (?, ?, ?, 'sending')""",
                (reply_id, attempt, now),
            )
            return Attempt(reply_id, attempt, row["customer_number"], row["text"])

    def finish(self, job: Attempt, error: str | None = None) -> bool:
        """Apenas a tentativa atual pode atualizar a entrega e seu registro.

        No teto de tentativas a linha é estacionada — `due_at=None`, então
        o `claim` nunca a pega de novo — e `failed_at` marca o descarte,
        para ficar explícito no banco. O estado continua 'pending' (o
        CHECK da tabela só aceita pending/sending/sent).
        """
        now = time.time()
        delay = min(2 ** min(job.attempt - 1, 6), MAX_DELAY_SECONDS)
        discard = _discarded(job.attempt, error)
        with self._connect() as conn:
            updated = conn.execute(
                """UPDATE whatsapp_outbox SET state=?, due_at=?, sent_at=?, failed_at=?
                   WHERE reply_id=? AND attempts=? AND state='sending'""",
                ("pending" if error else "sent",
                 None if (discard or not error) else now + delay,
                 None if error else now, now if discard else None,
                 job.reply_id, job.attempt),
            )
            if not updated.rowcount:
                return False
            conn.execute(
                """UPDATE whatsapp_attempts SET outcome=?, error_type=?, finished_at=?
                   WHERE reply_id=? AND attempt=?""",
                ("failed" if error else "sent", error, now, job.reply_id, job.attempt),
            )
        return True

    def send_one(self, client_id: str, instance: str, send: Callable[[str, str], bool],
                 reply_id: int | None = None) -> bool:
        """Retorna se houve trabalho. Somente True do transporte confirma a entrega."""
        job = self.claim(client_id, instance, reply_id)
        if job is None:
            return False
        token = current_reply_id.set(job.reply_id)
        try:
            error = None if send(job.number, job.text) is True else "NotConfirmed"
        except Exception as exc:
            # A mensagem da exceção pode incluir URL, credencial ou dados pessoais.
            # Quando a exceção traz a resposta HTTP (httpx.HTTPStatusError),
            # guarda o status junto ao nome da classe — é o que permite
            # distinguir 401 (token) de 403 (app/permissão) no painel.
            error = type(exc).__name__
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if isinstance(status, int):
                error = f"{error}:{status}"
        finally:
            current_reply_id.reset(token)
        if not self.finish(job, error):
            logger.warning("Tentativa expirada, resposta=%d tentativa=%d", job.reply_id, job.attempt)
        elif error and _discarded(job.attempt, error):
            if _is_permanent_error(error):
                logger.warning("Descartado como erro permanente, resposta=%d tentativa=%d erro=%s",
                               job.reply_id, job.attempt, error)
            else:
                logger.warning("Descartado após %d tentativas, resposta=%d erro=%s",
                               job.attempt, job.reply_id, error)
        elif error:
            logger.warning("Reenvio pendente, resposta=%d tentativa=%d erro=%s", job.reply_id, job.attempt, error)
        else:
            logger.info("Envio confirmado, resposta=%d tentativa=%d", job.reply_id, job.attempt)
        return True
