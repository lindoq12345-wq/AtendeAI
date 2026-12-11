import pytest


@pytest.fixture(autouse=True)
def sem_chaves_de_llm(monkeypatch):
    """Garante que nenhum teste chame uma API real por acidente."""
    for name in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "ATENDEAI_PROVIDER", "ATENDEAI_MODEL", "ATENDEAI_SEGMENT", "ATENDEAI_BUSINESS_NAME", "ATENDEAI_CLIENT_CONFIG"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def estado_whatsapp_limpo():
    """Primeira conversa/protocolo em memória não vazam entre testes."""
    import app.whatsapp as whatsapp

    whatsapp.reset_state()
    yield
    whatsapp.reset_state()
