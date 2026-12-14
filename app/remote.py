"""Suporte remoto (help desk) — adaptador RustDesk.

O AtendeAI NÃO controla nenhuma máquina: ele só organiza a sessão
remota dentro do chamado (oferta, aceite, aprovações, encerramento) e
registra tudo com hora e autor no ticket (``app/handover.py``). A
conexão de verdade acontece fora do bot, no cliente RustDesk — o
técnico e o cliente se conectam por lá, com o RustDesk instalado
(a partir do site oficial, rustdesk.com).

Por que RustDesk (decisão do MVP, ver
``workspace/projetos-venda/atendeai-suporte-remoto-mvp.md``): cliente
de código aberto (AGPL-3.0), gratuito e sem limite de uso comercial,
com modo de visualização e aprovação por sessão. AnyDesk/TeamViewer
gratuitos são só para uso pessoal — usar o gratuito para atender
cliente pagante pode ser bloqueado. Este módulo é o **adaptador
substituível**: se um dia trocar por AnyDesk pago ou outra ferramenta,
só esta camada muda — o resto do bot fala com a interface
``RemoteAdapter``, nunca com o RustDesk diretamente.

Regras duras (seção 3 do MVP):
- A sessão nasce sempre em MODO DE VISUALIZAÇÃO (só ver, sem
  controlar). Controle de mouse/teclado só com aprovação explícita
  separada ("SIM, AUTORIZO CONTROLE").
- Alteração de rede e reinício pedem aprovação específica separada
  cada um: aprovar o controle NÃO aprova rede nem reinício.
- Encerrar: a pessoa digita ENCERRAR no chat ou desconecta no
  RustDesk. Ao encerrar, nada fica ativo: sem senha permanente, sem
  acesso desacompanhado.
- O bot NUNCA pede senha de Windows, Wi-Fi, e-mail ou banco. O código
  de uso único da sessão RustDesk (6 dígitos, válido só para aquela
  sessão) vive só no cliente RustDesk: este módulo NÃO gera, NÃO pede
  e NÃO guarda nenhum código ou senha.

Este módulo NÃO faz rede: nenhum teste conecta em servidor RustDesk
(nem o público). O adaptador local só registra e organiza — é o que
permite testar o fluxo inteiro sem máquina real.
"""

import logging
from abc import ABC, abstractmethod
from datetime import datetime

from app.handover import get_store

logger = logging.getLogger("atendeai.remote")

# Categorias em que ver a tela do cliente ajuda a resolver. Fatura,
# negociação, contestação, pagamento e cancelamento NÃO entram: não há
# nada para ver na tela, e são assuntos de humano. "midia" e "outros"
# também não. "wifi_rede" (segmento suporte_tecnico, v0.11.0) entra:
# um problema de Wi-Fi no computador do cliente pode ser diagnosticado
# vendo a tela — a exceção continua sendo o sintoma de rede externa
# (LOS vermelha, falha massiva), barrado por EXTERNAL_NETWORK_KEYWORDS.
REMOTE_ELIGIBLE_CATEGORIES = (
    "sem_conexao",
    "internet_lenta",
    "wifi_senha",
    "wifi_rede",
    "computador",
    "impressora_scanner",
    "perifericos",
)

# Sintoma de rede externa (nada para ver na tela do cliente): o
# problema está na rua ou na central, e a sessão remota não resolve.
# O fluxo 2 do MVP (Wi-Fi sem internet, LOS vermelha) é esse caso.
EXTERNAL_NETWORK_KEYWORDS = (
    "los",
    "luz vermelha",
    "luz los",
    "falha massiva",
    "falha na região",
    "falha na regiao",
    "falha na rua",
)

# Textos do bot sobre a sessão remota. Nenhum deles pede senha, CPF ou
# código — o código de uso único do RustDesk nunca passa pelo chat.
OFFER_TEXT = (
    "Quer que um técnico veja sua tela com você? Responda SIM para aceitar. "
    "A sessão começa só em visualização — o técnico só vê sua tela, sem controlar nada."
)
ACCEPTED_TEXT = (
    "Sessão aberta em visualização — o técnico só está vendo sua tela. "
    "Para abrir: baixe o RustDesk no site oficial (rustdesk.com), abra o aplicativo "
    "e aceite o pedido de conexão quando ele chegar. "
    "Se o técnico precisar controlar seu mouse e teclado, ele vai pedir aqui e você "
    "responde SIM, AUTORIZO CONTROLE. Para encerrar a qualquer momento, digite ENCERRAR."
)
CONTROL_APPROVED_TEXT = (
    "Controle aprovado. Agora o técnico pode controlar seu mouse e teclado nesta sessão. "
    "Para encerrar a qualquer momento, digite ENCERRAR."
)
CONTROL_ALREADY_APPROVED_TEXT = (
    "O técnico já pode controlar nesta sessão. Para encerrar a qualquer momento, digite ENCERRAR."
)
RESTART_APPROVED_TEXT = (
    "Reinício autorizado. O técnico pode reiniciar seu computador agora, nesta sessão."
)
NETWORK_APPROVED_TEXT = (
    "Alteração de rede autorizada. O técnico pode fazer a alteração combinada agora, nesta sessão."
)
ENDED_TEXT = (
    "Sessão remota encerrada. Nenhum acesso ficou ativo — para uma nova sessão, é preciso aceitar de novo."
)
REFUSED_TEXT = (
    "Sem problema — seguimos sem a sessão remota. Seu chamado continua na fila e um técnico vai assumir."
)

REMOTE_TEXTS = (
    OFFER_TEXT,
    ACCEPTED_TEXT,
    CONTROL_APPROVED_TEXT,
    CONTROL_ALREADY_APPROVED_TEXT,
    RESTART_APPROVED_TEXT,
    NETWORK_APPROVED_TEXT,
    ENDED_TEXT,
    REFUSED_TEXT,
)


def _normalize(text: str) -> str:
    """Minúsculas, espaços colapsados, sem acento no 'não' do comando."""
    return " ".join(str(text or "").lower().strip().split())


def should_offer_remote(category: str, message: str) -> bool:
    """A sessão remota ajuda neste chamado?

    Só para problema no equipamento do cliente (conexão, Wi-Fi,
    computador, impressora, periférico). Nunca para fatura, pagamento
    ou cancelamento — e nunca quando o sintoma é de rede externa
    (LOS vermelha, falha massiva): aí não há o que ver na tela.
    """
    if (category or "") not in REMOTE_ELIGIBLE_CATEGORIES:
        return False
    normalized = _normalize(message)
    return not any(keyword in normalized for keyword in EXTERNAL_NETWORK_KEYWORDS)


class RemoteAdapter(ABC):
    """Interface da ferramenta remota (hoje RustDesk, amanhã outra).

    Nenhum método aqui conecta em servidor nem executa controle: eles
    só organizam e registram a sessão no chamado. A conexão real é
    feita no cliente RustDesk, fora do bot.
    """

    @abstractmethod
    def offer(self, protocol: str, *, now: datetime | None = None) -> dict | None:
        """Oferece a sessão no ticket (estado -> oferecida)."""

    @abstractmethod
    def accept(self, protocol: str, *, actor: str = "cliente", now: datetime | None = None) -> dict | None:
        """Aceite: cria a sessão em visualização. Devolve o ticket."""

    @abstractmethod
    def refuse(self, protocol: str, *, actor: str = "cliente", now: datetime | None = None) -> dict | None:
        """Cliente recusou a oferta (estado -> recusada)."""

    @abstractmethod
    def approve_control(self, protocol: str, *, actor: str = "cliente", now: datetime | None = None) -> dict | None:
        """Aprova o controle de mouse/teclado (estado -> em_controle)."""

    @abstractmethod
    def request_action(self, protocol: str, action: str, *, actor: str = "tecnico", detail: str = "", now: datetime | None = None) -> dict | None:
        """Registra o pedido de rede ou reinício (não autoriza nada)."""

    @abstractmethod
    def approve_action(self, protocol: str, action: str, *, actor: str = "cliente", now: datetime | None = None) -> dict | None:
        """Registra a aprovação do cliente para rede ou reinício."""

    @abstractmethod
    def end(self, protocol: str, *, actor: str = "cliente", reason: str = "", now: datetime | None = None) -> dict | None:
        """Encerra a sessão (estado -> encerrada)."""

    @abstractmethod
    def get_session(self, protocol: str) -> dict | None:
        """Sessão do ticket: ticket + eventos, ou None se não há ticket."""

    @abstractmethod
    def find_pending_offer(self, customer_number: str, client_id: str = "default") -> dict | None:
        """Ticket mais recente do cliente com oferta pendente (ou None)."""

    @abstractmethod
    def find_active_session(self, customer_number: str, client_id: str = "default") -> dict | None:
        """Ticket mais recente do cliente com sessão ativa (ou None)."""


class RustDeskAdapter(RemoteAdapter):
    """Adaptador RustDesk (registro local, sem rede).

    Gera o id da sessão (``RS-AAAAMMDD-NNNN``), muda os estados e
    registra os eventos no SQLite. Não fala o protocolo do RustDesk e
    não guarda código de uso único nem senha.
    """

    def _store(self):
        return get_store()

    def offer(self, protocol, *, now=None):
        return self._store().offer_remote_session(protocol, now=now)

    def accept(self, protocol, *, actor="cliente", now=None):
        return self._store().create_remote_session(protocol, actor=actor, now=now)

    def refuse(self, protocol, *, actor="cliente", now=None):
        return self._store().refuse_remote_session(protocol, actor=actor, now=now)

    def approve_control(self, protocol, *, actor="cliente", now=None):
        return self._store().approve_remote_control(protocol, actor=actor, now=now)

    def request_action(self, protocol, action, *, actor="tecnico", detail="", now=None):
        return self._store().request_remote_action(protocol, action, actor=actor, detail=detail, now=now)

    def approve_action(self, protocol, action, *, actor="cliente", now=None):
        return self._store().approve_remote_action(protocol, action, actor=actor, now=now)

    def end(self, protocol, *, actor="cliente", reason="", now=None):
        return self._store().end_remote_session(protocol, actor=actor, reason=reason, now=now)

    def get_session(self, protocol):
        store = self._store()
        ticket = store.get_ticket(protocol)
        if ticket is None:
            return None
        return {
            "protocol": ticket["protocol"],
            "session_id": ticket.get("remote_session_id") or "",
            "remote_status": ticket.get("remote_status") or "",
            "ticket": ticket,
            "events": store.get_remote_events(protocol),
        }

    def find_pending_offer(self, customer_number, client_id="default"):
        return self._store().find_remote_ticket(customer_number, ("oferecida",), client_id)

    def find_active_session(self, customer_number, client_id="default"):
        return self._store().find_remote_ticket(
            customer_number, ("em_visualizacao", "em_controle"), client_id
        )


def get_adapter() -> RemoteAdapter:
    """Adaptador padrão (RustDesk, registro local)."""
    return RustDeskAdapter()


def maybe_offer_remote(protocol: str, category: str, message: str, *, now: datetime | None = None, adapter: RemoteAdapter | None = None) -> bool:
    """Oferece a sessão no ticket, se o chamado permitir.

    Devolve True quando a oferta foi registrada. Nunca derruba o
    atendimento: se já houver oferta/sessão, só não oferece de novo.
    """
    if not should_offer_remote(category, message):
        return False
    try:
        offered = (adapter or get_adapter()).offer(protocol, now=now)
    except ValueError:
        logger.info("Sessão remota já oferecida/ativa no protocolo %s; sem nova oferta.", protocol)
        return False
    return offered is not None


def handle_remote_command(number: str, text: str, *, client_id: str = "default", now: datetime | None = None, adapter: RemoteAdapter | None = None) -> tuple[str, str, str] | None:
    """Comandos da sessão remota no chat (SIM / NÃO / ENCERRAR / aprovações).

    Devolve (resposta, protocolo, categoria) quando a mensagem é um
    comando de uma sessão existente — e None quando não é (aí o fluxo
    normal do bot assume). Só intercepta quando há oferta pendente ou
    sessão ativa para esse número: um "SIM" solto, sem oferta, segue
    o fluxo normal.
    """
    adapter = adapter or get_adapter()
    normalized = _normalize(text)

    if normalized == "encerrar":
        ticket = adapter.find_active_session(number, client_id)
        if ticket is None:
            return None
        adapter.end(ticket["protocol"], actor="cliente", reason="encerrado pelo cliente no chat", now=now)
        return ENDED_TEXT, ticket["protocol"], ticket["category"]

    if "autorizo controle" in normalized:
        ticket = adapter.find_active_session(number, client_id)
        if ticket is None:
            return None
        if (ticket.get("remote_status") or "") == "em_controle":
            return CONTROL_ALREADY_APPROVED_TEXT, ticket["protocol"], ticket["category"]
        adapter.approve_control(ticket["protocol"], actor="cliente", now=now)
        return CONTROL_APPROVED_TEXT, ticket["protocol"], ticket["category"]

    if "autorizo reiniciar" in normalized or "autorizo reinicio" in normalized:
        ticket = adapter.find_active_session(number, client_id)
        if ticket is None:
            return None
        adapter.approve_action(ticket["protocol"], "reinicio", actor="cliente", now=now)
        return RESTART_APPROVED_TEXT, ticket["protocol"], ticket["category"]

    if "autorizo rede" in normalized:
        ticket = adapter.find_active_session(number, client_id)
        if ticket is None:
            return None
        adapter.approve_action(ticket["protocol"], "rede", actor="cliente", now=now)
        return NETWORK_APPROVED_TEXT, ticket["protocol"], ticket["category"]

    if normalized in ("sim", "sim, aceito", "aceito"):
        ticket = adapter.find_pending_offer(number, client_id)
        if ticket is None:
            return None
        adapter.accept(ticket["protocol"], actor="cliente", now=now)
        return ACCEPTED_TEXT, ticket["protocol"], ticket["category"]

    if normalized in ("não", "nao", "não, obrigado", "nao, obrigado", "não obrigado", "nao obrigado"):
        ticket = adapter.find_pending_offer(number, client_id)
        if ticket is None:
            return None
        adapter.refuse(ticket["protocol"], actor="cliente", now=now)
        return REFUSED_TEXT, ticket["protocol"], ticket["category"]

    return None
