import base64
import logging
import os
import secrets
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from typing import Literal

# O uvicorn não configura o logger root: sem isto, os logs INFO do app
# (ex.: "Resposta enviada") são descartados e o Render só mostra
# WARNING/ERROR — o sucesso do envio ficava invisível e o silêncio do
# log parecia falha. Vale para o start padrão `uvicorn app.main:app`.
logging.basicConfig(level=logging.INFO)

from app import diagnostico as diagnostico_module
from app.agents.orchestrator import run_orchestrator
from app.assistant import assist_message
from app.client_config import load_client_config
from app.faq import search_faq
from app.handover import DEFAULT_LIMIT, MAX_LIMIT, STATUSES, diagnostico_publico, get_store, public_ticket
from app.remote import get_adapter
from app.schemas import OrchestrationResponse
from app.segments import SEGMENTS
from app.triage import analyze_message
from app.whatsapp import delivery_lifespan, router as whatsapp_router


def _basic_password(authorization: str | None) -> str | None:
    """Senha do HTTP Basic Auth (``Authorization: Basic base64(usuário:senha)``).

    O usuário é ignorado — a senha é a chave de admin. Devolve None
    quando não há Basic Auth no cabeçalho.
    """
    if not authorization or not authorization.startswith("Basic "):
        return None
    try:
        decoded = base64.b64decode(authorization[6:]).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - cabeçalho inválido não é auth válida
        return None
    _, _, password = decoded.partition(":")
    return password or None


def require_admin_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> None:
    """Protege a fila de transbordo: só quem tem a chave de admin vê
    número e mensagem de cliente.

    A chave vem de ``ATENDEAI_ADMIN_API_KEY`` (nunca versionada, veja
    ``.env.example``). Sem chave configurada, a fila responde 401 —
    fechada por padrão, nunca aberta por esquecimento. Comparação em
    tempo constante para não vazar a chave por timing.

    Duas formas de apresentar a chave (a mesma chave, sem segredo novo):
    ``X-API-Key`` (API, scripts, testes) ou HTTP Basic Auth com a chave
    como senha (o navegador — é o que o painel ``GET /painel`` usa: o
    navegador pede usuário/senha, guarda as credenciais da origem e as
    reenvia sozinho nas chamadas à API. A chave nunca aparece no
    HTML/JS servido). Sem nenhuma das duas, 401 com ``WWW-Authenticate:
    Basic`` — é o que faz o navegador abrir a janela de login.
    """
    expected = os.getenv("ATENDEAI_ADMIN_API_KEY") or ""
    if expected:
        if x_api_key and secrets.compare_digest(x_api_key, expected):
            return
        password = _basic_password(authorization)
        if password and secrets.compare_digest(password, expected):
            return
    raise HTTPException(
        status_code=401,
        detail="chave de admin inválida ou ausente",
        headers={"WWW-Authenticate": 'Basic realm="AtendeAI"'},
    )


def require_painel_auth(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> None:
    """Autenticação do painel do técnico (v0.11.0, decisão do Lindoq):
    duas credenciais, dois escopos — e a chave de admin continua
    abrindo tudo como antes.

    - Chave de admin (``ATENDEAI_ADMIN_API_KEY``, via ``X-API-Key`` ou
      HTTP Basic): abre o painel E toda a API, como hoje.
    - Senha do painel (``ATENDEAI_PAINEL_SENHA``, via ``X-API-Key`` ou
      HTTP Basic): abre SÓ o painel — ``GET /painel`` e os endpoints
      próprios do painel (``/painel/api/*``: resumo, assumir, resolver).
      Ela NÃO abre a API de transbordo (``GET /handover``,
      ``GET /handover/{protocolo}``), os endpoints de suporte
      (``/suporte/*``) nem ``GET /resumo-dia`` — esses continuam
      exigindo a chave de admin (ver ``require_admin_key``).

    Como configurar as duas (veja ``.env.example``): gere duas senhas
    longas e diferentes, uma por variável, e guarde só no ``.env`` —
    nunca versione, nunca cole no chat, nunca commite segredo. Sem
    senha do painel configurada, só a chave de admin abre o painel.
    Sem nenhuma das duas, 401 com ``WWW-Authenticate: Basic``.

    Os endpoints próprios do painel (``/painel/api/*``: resumo, fila,
    detalhe do ticket, assumir, resolver e as ações de sessão remota)
    usam esta autenticação — é o que a página ``GET /painel`` chama,
    então o painel inteiro funciona com a senha separada, sem a chave
    de admin. A senha do painel continua NÃO abrindo a API geral
    (``GET /handover``, ``GET /handover/{protocolo}``, ``/suporte/*``,
    ``GET /resumo-dia``): esses exigem a chave de admin, via
    ``require_admin_key``.

    Custo (decisão do Lindoq): esses endpoints são código dentro do
    próprio bot — mesmo app, mesmo servidor — e custam R$ 0. Não há
    serviço externo, hospedagem nova nem gasto novo aqui.
    """
    expected_admin = os.getenv("ATENDEAI_ADMIN_API_KEY") or ""
    if expected_admin:
        if x_api_key and secrets.compare_digest(x_api_key, expected_admin):
            return
        password = _basic_password(authorization)
        if password and secrets.compare_digest(password, expected_admin):
            return
    expected_painel = os.getenv("ATENDEAI_PAINEL_SENHA") or ""
    if expected_painel:
        if x_api_key and secrets.compare_digest(x_api_key, expected_painel):
            return
        password = _basic_password(authorization)
        if password and secrets.compare_digest(password, expected_painel):
            return
    raise HTTPException(
        status_code=401,
        detail="credencial do painel inválida ou ausente",
        headers={"WWW-Authenticate": 'Basic realm="AtendeAI"'},
    )

app = FastAPI(
    lifespan=delivery_lifespan,
    title="AtendeAI",
    description="Assistente de atendimento para classificar solicitações e consultar perguntas frequentes.",
    version="0.11.0",
)

# CORS só para o teste local da página de demonstração do BravaCode
# (http://127.0.0.1:3001 e http://localhost:3001). Nada de "*": nenhuma
# outra origem pode chamar a API pelo navegador.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:3001",
        "http://localhost:3001",
    ],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key"],
)

app.include_router(whatsapp_router)


class MessageRequest(BaseModel):
    message: str = Field(min_length=3, max_length=1000, description="Mensagem enviada pelo cliente")
    segment: str | None = Field(default=None, description="Segmento do cliente (clinica, laboratorio, provedor, comercio, imobiliaria); padrão: configuração do cliente")


@app.get("/")
def home():
    return {
        "project": "AtendeAI",
        "version": "0.11.0",
        "message": "API de atendimento está funcionando.",
    }


@app.get("/config")
def client_config():
    """Configuração pública do cliente (sem segredos): negócio, segmento, horários."""
    config = load_client_config()
    return {
        "business_name": config["business_name"],
        "segment": config["segment"],
        "business_hours": config["business_hours"],
    }


@app.post("/analyze")
def analyze(request: MessageRequest):
    return analyze_message(request.message, segment=request.segment)


@app.get("/faq")
def faq_search(q: str = Query(min_length=2, max_length=200, description="Termos para buscar na FAQ"), segment: str | None = Query(default=None)):
    results = search_faq(q, segment=segment or load_client_config()["segment"])
    return {"query": q, "count": len(results), "results": results}


@app.post("/assist")
def assist(request: MessageRequest):
    """Combina classificação, FAQ relacionada e indicação de revisão humana."""
    return assist_message(request.message, segment=request.segment)



@app.post("/orchestrate", response_model=OrchestrationResponse)
def orchestrate(request: MessageRequest):
    """Executa o fluxo multiagente: cliente, pesquisa, executor e supervisor."""
    return run_orchestrator(request.message, segment=request.segment)


def _fila_tickets(
    status: str | None = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> dict:
    """Lista da fila, com paginação. Mesma resposta em ``GET /handover``
    e em ``GET /painel/api/fila`` — o que muda é só a autenticação
    (admin na primeira, painel na segunda). Número mascarado e sem
    nome do cliente na listagem, nas duas (ver ``public_ticket``)."""
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=400, detail=f"status inválido: {status!r} (esperado um de {STATUSES})")
    tickets, total = get_store().list_tickets(status, limit=limit, offset=offset)
    return {"count": len(tickets), "total": total, "items": [public_ticket(t) for t in tickets]}


@app.get("/handover")
def handover_list(
    status: str | None = Query(default=None, description="Filtra por status: pendente, em_atendimento ou resolvido"),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Itens por página (máx. 100)"),
    offset: int = Query(default=0, ge=0, description="Itens a pular (paginação)"),
    _admin: None = Depends(require_admin_key),
):
    """Fila de transbordo humano (persistida em SQLite).

    Exige ``X-API-Key`` (chave de admin). Sem filtro, lista todos os
    tickets; com `?status=pendente`, só os aguardando atendente. É a
    fila que o painel da equipe consome. Os números vêm mascarados
    (``55629****1234``); o completo só aparece no detalhe do ticket.
    """
    return _fila_tickets(status, limit=limit, offset=offset)


def _chamado_detalhe(protocol: str) -> dict:
    """Chamado completo: ticket, diagnóstico estruturado, eventos da
    sessão remota e histórico. Mesma resposta em
    ``GET /suporte/chamado/{protocolo}`` e em
    ``GET /painel/api/ticket/{protocolo}`` — o que muda é só a
    autenticação. Aqui o número aparece completo e o nome do cliente
    também: é o detalhe que o atendente usa para ligar de volta ou
    abrir o WhatsApp, e só existe autenticado."""
    store = get_store()
    ticket = store.get_ticket(protocol)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"ticket não encontrado: {protocol}")
    return {
        "ticket": ticket,
        "diagnostico": diagnostico_publico(ticket),
        "remote_events": store.get_remote_events(protocol),
        "messages": store.list_messages(ticket["customer_number"], ticket.get("client_id")),
    }


@app.get("/handover/{protocol}")
def handover_detail(protocol: str, _admin: None = Depends(require_admin_key)):
    """Um ticket e o histórico de mensagens do cliente.

    Exige ``X-API-Key``. Aqui o número aparece completo — é o detalhe
    que o atendente usa para ligar de volta ou abrir o WhatsApp.
    """
    store = get_store()
    ticket = store.get_ticket(protocol)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"ticket não encontrado: {protocol}")
    return {"ticket": ticket, "messages": store.list_messages(ticket["customer_number"], ticket.get("client_id"))}


# ----------------------------------------------------------------------
# Suporte remoto (RustDesk) — o técnico cria a sessão, registra as
# aprovações que o cliente deu e encerra. Tudo exige X-API-Key.
# A sessão nasce em visualização; controle, rede e reinício precisam
# de aprovação específica do cliente, registrada aqui (a aprovação em
# si é do cliente — o técnico só registra o que o cliente autorizou,
# no chat ou por voz durante a sessão).
# ----------------------------------------------------------------------

class SessaoRemotaCreate(BaseModel):
    protocol: str = Field(min_length=8, max_length=20, description="Protocolo do ticket (AAAAMMDD-NNNN)")


class SessaoRemotaAprovar(BaseModel):
    tipo: Literal["controle", "rede", "reinicio"] = Field(description="O que o cliente autorizou: controle de mouse/teclado, alteração de rede ou reinício")


class SessaoRemotaEncerrar(BaseModel):
    motivo: str = Field(default="", max_length=500, description="Motivo do encerramento (opcional)")


def _sessao_payload(protocol: str) -> dict:
    session = get_adapter().get_session(protocol)
    if session is None:
        raise HTTPException(status_code=404, detail=f"ticket não encontrado: {protocol}")
    return {
        "protocol": session["protocol"],
        "session_id": session["session_id"],
        "remote_status": session["remote_status"],
        "events": session["events"],
    }


def _sessao_remota_criar(protocol: str) -> dict:
    """Cria a sessão remota de um ticket com oferta pendente.

    Lógica compartilhada por ``POST /suporte/sessao-remota`` (admin) e
    ``POST /painel/api/ticket/{protocol}/sessao-remota`` (painel).
    O técnico só cria a sessão quando o cliente já aceitou a oferta
    (pelo chat, com SIM) — sem oferta, não há sessão. A sessão nasce
    em visualização; o controle precisa de aprovação separada.
    """
    adapter = get_adapter()
    ticket = get_store().get_ticket(protocol)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"ticket não encontrado: {protocol}")
    try:
        adapter.accept(protocol, actor="tecnico")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return _sessao_payload(protocol)


@app.post("/suporte/sessao-remota")
def sessao_remota_criar(request: SessaoRemotaCreate, _admin: None = Depends(require_admin_key)):
    """Cria a sessão remota de um ticket com oferta pendente.

    O técnico só cria a sessão quando o cliente já aceitou a oferta
    (pelo chat, com SIM) — sem oferta, não há sessão. A sessão nasce
    em visualização; o controle precisa de aprovação separada.
    """
    return _sessao_remota_criar(request.protocol)


def _sessao_remota_aprovar(session_id: str, tipo: str) -> dict:
    """Registra uma aprovação que o cliente deu (controle, rede ou reinício).

    Lógica compartilhada por ``POST /suporte/sessao-remota/{id}/aprovar``
    (admin) e ``POST /painel/api/sessao-remota/{id}/aprovar`` (painel).
    Cada tipo é independente: aprovar o controle NÃO aprova rede nem
    reinício. A aprovação é do cliente — o técnico registra aqui o que
    o cliente autorizou, no chat ou por voz durante a sessão.
    """
    adapter = get_adapter()
    ticket = get_store().find_ticket_by_session_id(session_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"sessão remota não encontrada: {session_id}")
    try:
        if tipo == "controle":
            adapter.approve_control(ticket["protocol"], actor="tecnico")
        else:
            adapter.approve_action(ticket["protocol"], tipo, actor="tecnico")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return _sessao_payload(ticket["protocol"])


@app.post("/suporte/sessao-remota/{session_id}/aprovar")
def sessao_remota_aprovar(session_id: str, request: SessaoRemotaAprovar, _admin: None = Depends(require_admin_key)):
    """Registra uma aprovação que o cliente deu (controle, rede ou reinício).

    Cada tipo é independente: aprovar o controle NÃO aprova rede nem
    reinício. A aprovação é do cliente — o técnico registra aqui o que
    o cliente autorizou, no chat ou por voz durante a sessão.
    """
    return _sessao_remota_aprovar(session_id, request.tipo)


def _sessao_remota_encerrar(session_id: str, motivo: str) -> dict:
    """Encerra a sessão remota. Terminal: sem sessão, sem acesso.

    Lógica compartilhada por ``POST /suporte/sessao-remota/{id}/encerrar``
    (admin) e ``POST /painel/api/sessao-remota/{id}/encerrar`` (painel).
    """
    adapter = get_adapter()
    ticket = get_store().find_ticket_by_session_id(session_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"sessão remota não encontrada: {session_id}")
    try:
        adapter.end(ticket["protocol"], actor="tecnico", reason=motivo or "encerrado pelo técnico")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return _sessao_payload(ticket["protocol"])


@app.post("/suporte/sessao-remota/{session_id}/encerrar")
def sessao_remota_encerrar(session_id: str, request: SessaoRemotaEncerrar, _admin: None = Depends(require_admin_key)):
    """Encerra a sessão remota. Terminal: sem sessão, sem acesso."""
    return _sessao_remota_encerrar(session_id, request.motivo)


@app.get("/suporte/chamado/{protocol}")
def suporte_chamado(protocol: str, _admin: None = Depends(require_admin_key)):
    """Chamado completo: ticket, diagnóstico estruturado, eventos da
    sessão remota e histórico.

    Exige ``X-API-Key`` ou Basic Auth (ver ``require_admin_key``). É o
    que o técnico vê ao assumir um chamado: equipamento/sintoma, as
    perguntas e respostas, o que já foi tentado, o diagnóstico e tudo
    que já aconteceu na sessão remota, com hora e autor.
    """
    return _chamado_detalhe(protocol)


# ----------------------------------------------------------------------
# Diagnóstico estruturado (guia de suporte) — diálogo por endpoints.
# Sem auth (mesma fronteira de confiança do webhook do WhatsApp: o
# número de quem escreve é a identidade; nada aqui devolve dado de
# outro cliente). O bot nunca pede CPF/senha; sem resposta validada,
# o chamado vai para revisão humana com protocolo.
# ----------------------------------------------------------------------

class SuporteMensagem(BaseModel):
    number: str = Field(min_length=8, max_length=20, description="Número de quem escreve (só dígitos, fictício nos testes)")
    message: str = Field(min_length=3, max_length=1000, description="Mensagem do cliente")


def _numero_limpo(number: str) -> str:
    digits = "".join(ch for ch in str(number) if ch.isdigit())
    if not digits:
        raise HTTPException(status_code=422, detail="number precisa ter dígitos")
    return digits


@app.post("/suporte/iniciar")
def suporte_iniciar(request: SuporteMensagem):
    """Abre o diálogo de suporte: identifica equipamento e sintoma a
    partir da 1ª mensagem, cria o chamado e faz a primeira pergunta."""
    store = get_store()
    client_id = load_client_config().get("client_id", "default")
    return diagnostico_module.iniciar(
        store, number=_numero_limpo(request.number), message=request.message, client_id=client_id
    )


@app.post("/suporte/responder")
def suporte_responder(request: SuporteMensagem):
    """Avança o diagnóstico do chamado ativo deste número (pergunta →
    verificação → resolve pelo guia ou encaminha ao técnico)."""
    store = get_store()
    client_id = load_client_config().get("client_id", "default")
    return diagnostico_module.responder(
        store, number=_numero_limpo(request.number), message=request.message, client_id=client_id
    )


@app.get("/resumo-dia")
def resumo_dia(data: str | None = Query(default=None, description="Dia (AAAA-MM-DD); padrão: hoje"),
               _admin: None = Depends(require_admin_key)):
    """Resumo do dia do dono (lado pessoal, só leitura, autenticado):
    quantos chamados abriram, quantos o guia resolveu sozinho, quantos
    esperam técnico, com protocolo."""
    if data is not None:
        try:
            day = date.fromisoformat(data)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"data inválida: {data!r} (esperado AAAA-MM-DD)")
    else:
        day = date.today()
    return get_store().resumo_dia(day)


# ----------------------------------------------------------------------
# Painel do técnico (v0.11.0) — uma página servida pelo próprio app,
# sem dependência nova e sem hospedagem nova. Autenticação: HTTP Basic
# Auth com a chave de admin como senha, ou com a senha própria do
# painel (ATENDEAI_PAINEL_SENHA) — ver require_painel_auth. A senha do
# painel abre só o painel (GET /painel e /painel/api/*); a página
# chama SÓ os endpoints próprios do painel (/painel/api/*) — o
# navegador reenvia as credenciais Basic sozinho, por ser mesma
# origem, e a senha do painel abre todos eles. A API geral
# (GET /handover, /suporte/*, GET /resumo-dia) continua exigindo a
# chave de admin e a página NÃO a chama mais. Notificação: polling a
# cada 15s + alerta visual e sonoro quando chega um chamado novo ou
# uma sessão remota é aceita. Sem push de WhatsApp (só com a API
# oficial da Meta/CNPJ, passo futuro) e sem e-mail — decisão
# documentada no CHANGELOG da v0.11.0.
#
# Custo (decisão do Lindoq): os endpoints /painel/api/* são código
# dentro do próprio bot — mesmo app, mesmo servidor — e custam R$ 0.
# Não há serviço externo nem hospedagem nova aqui.
# ----------------------------------------------------------------------

_PAINEL_HTML = (Path(__file__).resolve().parent / "painel.html").read_text(encoding="utf-8")


@app.get("/painel", response_class=HTMLResponse)
def painel(_admin: None = Depends(require_painel_auth)):
    """Página do painel do técnico (HTML + JS, sem dependência nova)."""
    return _PAINEL_HTML


# Categorias sensíveis em qualquer segmento: são o primeiro critério
# de urgência do dashboard (ver _ordenar_urgentes).
_CATEGORIAS_SENSIVEIS = frozenset(
    cat for seg in SEGMENTS.values() for cat in seg.get("sensitive_categories", ())
)


def _ordenar_urgentes(tickets: list[dict]) -> list[dict]:
    """Os casos mais urgentes no topo. Regra simples e documentada:
    1) categoria sensível do segmento (pagamento, cancelamento,
    negociação, contestação, urgência, acesso remoto...) primeiro;
    2) dentro do mesmo grupo, o mais antigo primeiro (quem espera há
    mais tempo). Não há "score" escondido: a ordem é só isso.

    O painel usa a mesma regra no banco (store.list_urgentes); esta
    função segue como a especificação da ordem em Python.
    """
    abertos = [t for t in tickets if t["status"] in ("pendente", "em_atendimento")]
    return sorted(
        abertos,
        key=lambda t: (0 if t["category"] in _CATEGORIAS_SENSIVEIS else 1, t["created_at"], t["protocol"]),
    )


@app.get("/painel/api/resumo")
def painel_resumo(_admin: None = Depends(require_painel_auth)):
    """Dados do dashboard do painel: contagens do dia e os casos mais
    urgentes no topo. É o que a tela principal lê antes da lista."""
    store = get_store()
    resumo = store.resumo_dia()
    urgentes = store.list_urgentes(_CATEGORIAS_SENSIVEIS, limit=8)
    return {
        **resumo,
        "urgentes": [
            {
                "protocol": t["protocol"],
                "category": t["category"],
                "status": t["status"],
                "customer_number": public_ticket(t)["customer_number"],
                "equipamento": t.get("equipamento") or "",
                "created_at": t["created_at"],
                "motivo": (
                    "categoria sensível"
                    if t["category"] in _CATEGORIAS_SENSIVEIS
                    else "aguardando há mais tempo"
                ),
            }
            for t in urgentes
        ],
    }


def _painel_mudar_status(protocol: str, status: str, suporte_status: str) -> dict:
    """Assumir/resolver a partir do painel. Muda o status da fila e,
    quando o chamado é de suporte, o status do suporte junto — as duas
    mudanças na mesma transação (ver mudar_status_painel): se o guia
    não admitir a transferência nessa etapa, nada muda e volta 409."""
    store = get_store()
    ticket = store.get_ticket(protocol)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"ticket não encontrado: {protocol}")
    if (ticket.get("suporte_status") or "") in ("aberto", "aguardando_tecnico", "em_atendimento"):
        try:
            ticket = store.mudar_status_painel(
                protocol, status, suporte_status,
                resolucao="tecnico" if status == "resolvido" else None)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
    else:
        try:
            store.update_status(protocol, status)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        ticket = store.get_ticket(protocol)
    return {"ticket": ticket}


@app.post("/painel/api/ticket/{protocol}/assumir")
def painel_assumir(protocol: str, _admin: None = Depends(require_painel_auth)):
    """Técnico assume o chamado (fila -> em_atendimento)."""
    return _painel_mudar_status(protocol, "em_atendimento", "em_atendimento")


@app.post("/painel/api/ticket/{protocol}/resolver")
def painel_resolver(protocol: str, _admin: None = Depends(require_painel_auth)):
    """Técnico marca o chamado como resolvido."""
    return _painel_mudar_status(protocol, "resolvido", "resolvido")


@app.get("/painel/api/fila")
def painel_fila(
    status: str | None = Query(default=None, description="Filtra por status: pendente, em_atendimento ou resolvido"),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Itens por página (máx. 100)"),
    offset: int = Query(default=0, ge=0, description="Itens a pular (paginação)"),
    _admin: None = Depends(require_painel_auth),
):
    """Fila do painel: a mesma lista de ``GET /handover``, mas com a
    autenticação do painel (``require_painel_auth``) — é o que a página
    lê, então a lista carrega também com a senha do painel, sem a
    chave de admin. Número mascarado e sem nome do cliente, como na
    API geral (ver ``_fila_tickets``)."""
    return _fila_tickets(status, limit=limit, offset=offset)


@app.get("/painel/api/ticket/{protocol}")
def painel_ticket(protocol: str, _admin: None = Depends(require_painel_auth)):
    """Detalhe do ticket no painel: o mesmo chamado completo de
    ``GET /suporte/chamado/{protocolo}``, mas com a autenticação do
    painel — é o que a página abre ao clicar num item da fila. Número
    completo e nome do cliente só aqui, autenticado (ver
    ``_chamado_detalhe``)."""
    return _chamado_detalhe(protocol)


@app.post("/painel/api/ticket/{protocol}/sessao-remota")
def painel_sessao_remota_criar(protocol: str, _admin: None = Depends(require_painel_auth)):
    """Cria a sessão remota a partir do painel (mesma regra de
    ``POST /suporte/sessao-remota``: só com oferta pendente; a sessão
    nasce em visualização)."""
    return _sessao_remota_criar(protocol)


@app.post("/painel/api/sessao-remota/{session_id}/aprovar")
def painel_sessao_remota_aprovar(session_id: str, request: SessaoRemotaAprovar, _admin: None = Depends(require_painel_auth)):
    """Registra no painel uma aprovação que o cliente deu (controle,
    rede ou reinício) — mesma regra de
    ``POST /suporte/sessao-remota/{id}/aprovar``."""
    return _sessao_remota_aprovar(session_id, request.tipo)


@app.post("/painel/api/sessao-remota/{session_id}/encerrar")
def painel_sessao_remota_encerrar(session_id: str, request: SessaoRemotaEncerrar, _admin: None = Depends(require_painel_auth)):
    """Encerra a sessão remota a partir do painel — mesma regra de
    ``POST /suporte/sessao-remota/{id}/encerrar``."""
    return _sessao_remota_encerrar(session_id, request.motivo)
