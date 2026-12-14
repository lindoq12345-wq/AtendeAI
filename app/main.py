import os
import secrets

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.agents.orchestrator import run_orchestrator
from app.assistant import assist_message
from app.client_config import load_client_config
from app.faq import search_faq
from app.handover import DEFAULT_LIMIT, MAX_LIMIT, STATUSES, get_store, public_ticket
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
    version="0.9.0",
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
        "version": "0.9.0",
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
