import pytest


@pytest.fixture(autouse=True)
def sem_chaves_de_llm(monkeypatch):
    """Garante que nenhum teste chame uma API real por acidente."""
    for name in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "ATENDEAI_PROVIDER", "ATENDEAI_MODEL", "ATENDEAI_SEGMENT", "ATENDEAI_BUSINESS_NAME", "ATENDEAI_CLIENT_CONFIG"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def estado_whatsapp_limpo(tmp_path, monkeypatch):
    """Primeira conversa/protocolo não vazam entre testes.

    Cada teste usa um banco SQLite temporário, então tickets e histórico
    de um teste nunca aparecem no seguinte — e nada escreve no banco
    real (data/atendeai.db) durante os testes.
    """
    from app import whatsapp

    monkeypatch.setenv("ATENDEAI_DB_PATH", str(tmp_path / "atendeai-teste.db"))
    whatsapp.reset_state()
    yield
    whatsapp.reset_state()
