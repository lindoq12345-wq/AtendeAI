"""Configuração por cliente (Fase 0): um arquivo JSON por implantação.

Implantar um cliente novo é preencher `config/cliente.json` (nome do
negócio, segmento, horários e, se quiser, textos próprios) — sem editar
código. Variáveis de ambiente têm precedência para uso em Docker:
  ATENDEAI_CLIENT_CONFIG  caminho do arquivo de configuração
  ATENDEAI_SEGMENT        clinica | laboratorio | provedor | comercio | imobiliaria
  ATENDEAI_BUSINESS_NAME  nome do negócio exibido nas mensagens
  ATENDEAI_CLIENT_ID      identificador do cliente (fila multi-cliente; padrão: "default")
"""
import json
import os
from datetime import datetime, time
from pathlib import Path

from app.segments import DEFAULT_SEGMENT, get_segment, segment_name

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "cliente.json"

DEFAULT_CONFIG = {
    "client_id": "default",
    "business_name": "Loja Exemplo",
    "segment": DEFAULT_SEGMENT,
    "welcome_enabled": True,
    "business_hours": {
        # weekday(): segunda=0 ... domingo=6
        "days": [0, 1, 2, 3, 4],
        "start": "08:00",
        "end": "18:00",
        "label": "de segunda a sexta, das 8h às 18h",
    },
    # Textos opcionais por cliente; vazio = usa o texto do segmento.
    "texts": {},
}


def load_client_config(path: str | Path | None = None) -> dict:
    """Carrega a configuração do cliente com padrões seguros.

    Arquivo ausente ou inválido nunca derruba o atendimento: volta aos
    padrões de demonstração (segmento comércio).
    """
    config = json.loads(json.dumps(DEFAULT_CONFIG))  # cópia profunda
    config_path = Path(path or os.getenv("ATENDEAI_CLIENT_CONFIG") or DEFAULT_CONFIG_PATH)
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if isinstance(data, dict):
        for key in ("client_id", "business_name", "segment", "welcome_enabled"):
            if key in data:
                config[key] = data[key]
        if isinstance(data.get("business_hours"), dict):
            config["business_hours"].update(data["business_hours"])
        if isinstance(data.get("texts"), dict):
            config["texts"] = {k: v for k, v in data["texts"].items() if isinstance(v, str) and v.strip()}

    if os.getenv("ATENDEAI_SEGMENT"):
        config["segment"] = os.environ["ATENDEAI_SEGMENT"]
    if os.getenv("ATENDEAI_BUSINESS_NAME"):
        config["business_name"] = os.environ["ATENDEAI_BUSINESS_NAME"]
    if os.getenv("ATENDEAI_CLIENT_ID"):
        config["client_id"] = os.environ["ATENDEAI_CLIENT_ID"]
    if not str(config.get("client_id") or "").strip():
        config["client_id"] = DEFAULT_CONFIG["client_id"]

    config["segment"] = segment_name(config.get("segment"))
    if not str(config.get("business_name") or "").strip():
        config["business_name"] = DEFAULT_CONFIG["business_name"]
    return config


def render_text(config: dict, kind: str, **extra) -> str:
    """Renderiza um texto (welcome/handoff/off_hours/media_ack).

    Texto próprio do cliente em config["texts"][kind] tem precedência
    sobre o texto-modelo do segmento.
    """
    template = config.get("texts", {}).get(kind) or get_segment(config.get("segment"))[kind]
    values = {
        "business_name": config["business_name"],
        "hours_label": config["business_hours"].get("label", DEFAULT_CONFIG["business_hours"]["label"]),
        "protocol": extra.get("protocol", ""),
        "category_label": extra.get("category_label", "atendimento"),
    }
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template


def _parse_time(value: str, fallback: time) -> time:
    try:
        hour, minute = str(value).split(":")
        return time(int(hour), int(minute))
    except (ValueError, AttributeError):
        return fallback


def is_business_hours(config: dict, now: datetime | None = None) -> bool:
    """True se `now` (padrão: agora, horário local) está no horário da equipe."""
    now = now or datetime.now()
    hours = config.get("business_hours", {})
    days = hours.get("days", DEFAULT_CONFIG["business_hours"]["days"])
    start = _parse_time(hours.get("start", "08:00"), time(8, 0))
    end = _parse_time(hours.get("end", "18:00"), time(18, 0))
    return now.weekday() in days and start <= now.time() < end
