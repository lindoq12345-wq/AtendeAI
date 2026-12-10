from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

DEMO_ORIGINS = ["http://127.0.0.1:3001", "http://localhost:3001"]


def test_preflight_para_origem_da_demo_recebe_cors():
    for origin in DEMO_ORIGINS:
        response = client.options(
            "/assist",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin


def test_resposta_da_demo_recebe_cors():
    response = client.get("/", headers={"Origin": "http://127.0.0.1:3001"})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:3001"


def test_outra_origem_nao_recebe_cors():
    response = client.get("/", headers={"Origin": "https://exemplo-malicioso.com"})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
