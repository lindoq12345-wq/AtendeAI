from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.agents.orchestrator import run_orchestrator
from app.assistant import assist_message
from app.schemas import OrchestrationResponse
from app.faq import search_faq
from app.triage import analyze_message
from app.whatsapp import router as whatsapp_router

app = FastAPI(
    title="AtendeAI",
    description="Assistente de atendimento para classificar solicitações e consultar perguntas frequentes.",
    version="0.5.0",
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


@app.get("/")
def home():
    return {
        "project": "AtendeAI",
        "version": "0.5.0",
        "message": "API de atendimento está funcionando.",
    }


@app.post("/analyze")
def analyze(request: MessageRequest):
    return analyze_message(request.message)


@app.get("/faq")
def faq_search(q: str = Query(min_length=2, max_length=200, description="Termos para buscar na FAQ")):
    results = search_faq(q)
    return {"query": q, "count": len(results), "results": results}


@app.post("/assist")
def assist(request: MessageRequest):
    """Combina classificação, FAQ relacionada e indicação de revisão humana."""
    return assist_message(request.message)



@app.post("/orchestrate", response_model=OrchestrationResponse)
def orchestrate(request: MessageRequest):
    """Executa o fluxo multiagente: cliente, pesquisa, executor e supervisor."""
    return run_orchestrator(request.message)
