import os
import secrets

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Literal

from app.agents.orchestrator import run_orchestrator
from app.assistant import assist_message
from app.client_config import load_client_config
from app.faq import search_faq
from app.handover import DEFAULT_LIMIT, MAX_LIMIT, STATUSES, get_store, public_ticket
from app.remote import get_adapter
from app.schemas import OrchestrationResponse
from app.triage import analyze_message
from app.whatsapp import router as whatsapp_router


def require_admin_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    """Protege a fila de transbordo: só quem tem a chave de admin vê
    número e mensagem de cliente.

    A chave vem de ``ATENDEAI_ADMIN_API_KEY`` (nunca versionada, veja
    ``.env.example``). Sem chave configurada, a fila responde 401 —
    fechada por padrão, nunca aberta por esquecimento. Comparação em
    tempo constante para não vazar a chave por timing.
    """
    expected = os.getenv("ATENDEAI_ADMIN_API_KEY") or ""
    if not expected or not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(status_code=401, detail="chave de admin inválida ou ausente")

app = FastAPI(
    title="AtendeAI",
    description="Assistente de atendimento para classificar solicitações e consultar perguntas frequentes.",
    version="0.10.0",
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
        "version": "0.10.0",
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
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=400, detail=f"status inválido: {status!r} (esperado um de {STATUSES})")
    tickets, total = get_store().list_tickets(status, limit=limit, offset=offset)
    return {"count": len(tickets), "total": total, "items": [public_ticket(t) for t in tickets]}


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


@app.post("/suporte/sessao-remota")
def sessao_remota_criar(request: SessaoRemotaCreate, _admin: None = Depends(require_admin_key)):
    """Cria a sessão remota de um ticket com oferta pendente.

    O técnico só cria a sessão quando o cliente já aceitou a oferta
    (pelo chat, com SIM) — sem oferta, não há sessão. A sessão nasce
    em visualização; o controle precisa de aprovação separada.
    """
    adapter = get_adapter()
    ticket = get_store().get_ticket(request.protocol)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"ticket não encontrado: {request.protocol}")
    try:
        adapter.accept(request.protocol, actor="tecnico")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return _sessao_payload(request.protocol)


@app.post("/suporte/sessao-remota/{session_id}/aprovar")
def sessao_remota_aprovar(session_id: str, request: SessaoRemotaAprovar, _admin: None = Depends(require_admin_key)):
    """Registra uma aprovação que o cliente deu (controle, rede ou reinício).

    Cada tipo é independente: aprovar o controle NÃO aprova rede nem
    reinício. A aprovação é do cliente — o técnico registra aqui o que
    o cliente autorizou, no chat ou por voz durante a sessão.
    """
    adapter = get_adapter()
    ticket = get_store().find_ticket_by_session_id(session_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"sessão remota não encontrada: {session_id}")
    try:
        if request.tipo == "controle":
            adapter.approve_control(ticket["protocol"], actor="tecnico")
        else:
            adapter.approve_action(ticket["protocol"], request.tipo, actor="tecnico")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return _sessao_payload(ticket["protocol"])


@app.post("/suporte/sessao-remota/{session_id}/encerrar")
def sessao_remota_encerrar(session_id: str, request: SessaoRemotaEncerrar, _admin: None = Depends(require_admin_key)):
    """Encerra a sessão remota. Terminal: sem sessão, sem acesso."""
    adapter = get_adapter()
    ticket = get_store().find_ticket_by_session_id(session_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"sessão remota não encontrada: {session_id}")
    try:
        adapter.end(ticket["protocol"], actor="tecnico", reason=request.motivo or "encerrado pelo técnico")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return _sessao_payload(ticket["protocol"])


@app.get("/suporte/chamado/{protocol}")
def suporte_chamado(protocol: str, _admin: None = Depends(require_admin_key)):
    """Chamado completo: ticket, eventos da sessão remota e histórico.

    Exige ``X-API-Key``. É o que o técnico vê ao assumir um chamado:
    equipamento/sintoma na mensagem, diagnóstico no motivo da revisão
    e tudo que já aconteceu na sessão remota, com hora e autor.
    """
    store = get_store()
    ticket = store.get_ticket(protocol)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"ticket não encontrado: {protocol}")
    return {
        "ticket": ticket,
        "remote_events": store.get_remote_events(protocol),
        "messages": store.list_messages(ticket["customer_number"], ticket.get("client_id")),
    }
