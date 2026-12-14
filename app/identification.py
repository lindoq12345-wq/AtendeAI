"""Identificação do cliente no WhatsApp (regra do call center, 14/12/2026).

Para ser identificado, o cliente precisa do CPF OU do telefone
cadastrado, COM NOME COMPLETO. No WhatsApp o bot já tem o número de
quem escreveu — esse é o telefone cadastrado. O bot pede o nome
completo e registra no ticket. O bot NUNCA pede CPF no chat: o CPF só
o atendente humano pede, por ligação.

O bot é sem memória de conversa: cada mensagem é classificada
isoladamente. Por isso o ciclo é mínimo e honesto:

- o ticket nasce com a identificação pendente (``customer_name`` vazio);
- a resposta do fluxo sensível pede o nome completo;
- quando o cliente responde com o nome, ele é registrado no ticket
  pendente daquele número (``app/handover.py``);
- não existe cadastro de clientes: a validação do número contra o
  cadastro fica para o humano (passo futuro, com o CRM).
"""
import re

# Prefixos que o cliente usa ao responder com o nome ("meu nome é ...").
_NAME_PREFIXES = ("meu nome é ", "meu nome e ", "sou a ", "sou o ", "sou ", "me chamo ")

# Partículas do nome que ficam minúsculas ("Maria da Silva").
_NAME_PARTICLES = {"da", "de", "do", "das", "dos", "e"}

# Saudações e frases curtas que passam no formato "duas palavras, só
# letras" mas não são nome de ninguém — nunca viram identificação.
_NOT_A_NAME = {
    "bom dia", "boa tarde", "boa noite", "tudo bem", "tudo bom",
    "obrigado", "obrigada", "muito obrigado", "muito obrigada",
    "por favor", "de nada",
}

IDENTIFICATION_REQUEST = (
    "Para identificar você no atendimento, me informe seu nome completo, por favor."
)


def _normalize(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def _strip_prefix(normalized: str) -> str:
    for prefix in _NAME_PREFIXES:
        if normalized.startswith(prefix):
            return normalized[len(prefix):].strip()
    return normalized


def extract_name(text: str) -> str | None:
    """Devolve o nome completo, ou None se a mensagem não parece um nome.

    Nome completo = duas ou mais palavras, só letras (acentuadas),
    hífen ou apóstrofo, cada palavra com 2+ letras, 3–80 caracteres
    no total. Um só primeiro nome não identifica ninguém.
    """
    normalized = _strip_prefix(_normalize(text))
    if normalized in _NOT_A_NAME:
        return None
    if not 3 <= len(normalized) <= 80:
        return None
    words = normalized.split(" ")
    if len(words) < 2 or any(len(word) < 2 for word in words):
        return None
    if not all(re.fullmatch(r"[a-zà-ú'’-]+", word) for word in words):
        return None
    titled = [
        word if (i > 0 and word in _NAME_PARTICLES) else word.capitalize()
        for i, word in enumerate(words)
    ]
    return " ".join(titled)
