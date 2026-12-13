from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.agents.orchestrator import run_orchestrator
from app.assistant import assist_message
from app.client_config import load_client_config
from app.faq import search_faq
from app.handover import STATUSES, get_store
from app.schemas import OrchestrationResponse
from app.triage import analyze_message
from app.whatsapp import router as whatsapp_router

app = FastAPI(
    title="AtendeAI",
    description="Assistente de atendimento para classificar solicitações e consultar perguntas frequentes.",
    version="0.7.0",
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
    allow_headers=["Content-Type"],
)

app.include_router(whatsapp_router)


class MessageRequest(BaseModel):
    message: str = Field(min_length=3, max_length=1000, description="Mensagem enviada pelo cliente")
    segment: str | None = Field(default=None, description="Segmento do cliente (clinica, laboratorio, provedor, comercio, imobiliaria); padrão: configuração do cliente")


@app.get("/")
def home():
    return {
        "project": "AtendeAI",
        "version": "0.7.0",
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
def handover_list(status: str | None = Query(default=None, description="Filtra por status: pendente, em_atendimento ou resolvido")):
    """Fila de transbordo humano (persistida em SQLite).

    Sem filtro, lista todos os tickets; com `?status=pendente`, só os
    aguardando atendente. É a fila que o painel da equipe consome.
    """
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=400, detail=f"status inválido: {status!r} (esperado um de {STATUSES})")
    tickets = get_store().list_tickets(status)
    return {"count": len(tickets), "tickets": tickets}


@app.get("/handover/{protocol}")
def handover_detail(protocol: str):
    """Um ticket e o histórico de mensagens do cliente."""
    store = get_store()
    ticket = store.get_ticket(protocol)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"ticket não encontrado: {protocol}")
    return {"ticket": ticket, "messages": store.list_messages(ticket["customer_number"])}
