"""Triagem determinística em português; intenções sensíveis têm precedência."""

import re
import unicodedata

CATEGORIES = {
    "atraso_entrega": {"priority": "alta", "reply": "Sinto muito pela demora. Vou verificar o andamento da entrega e ajudar você a encontrar uma solução."},
    "pedido_errado": {"priority": "alta", "reply": "Peço desculpas pelo ocorrido. Vou registrar o problema com seu pedido para que a equipe possa analisar e orientar a solução."},
    "pagamento": {"priority": "media", "reply": "Entendi sua dúvida sobre pagamento. Vou direcionar a solicitação para conferência dos dados e orientação sobre os próximos passos."},
    "cancelamento": {"priority": "media", "reply": "Posso ajudar com sua solicitação de cancelamento. Vou verificar as condições do pedido antes de confirmar qualquer ação."},
}
DEFAULT_RESULT = {"category": "outros", "priority": "baixa", "suggested_reply": "Obrigado por entrar em contato. Pode explicar um pouco mais o que aconteceu para que eu possa ajudar?"}

# Frases específicas ganham de termos genéricos; pagamento ganha de cancelamento
# para manter a revisão humana e encaminhar ao fluxo financeiro quando ambos aparecem.
_RULES = {
    "pagamento": (
        "cobranca", "cobrancas", "cobrado", "cobrada", "cobrou", "cobraram",
        "pagamento", "pagamentos", "paguei", "pagar", "pagou", "pix", "cartao",
        "estorno", "estornar", "reembolso", "reembolsar", "dinheiro de volta",
        "devolva meu dinheiro", "devolve meu dinheiro", "devolucao do dinheiro",
        "valor de volta", "valor foi debitado", "debitaram",
    ),
    "cancelamento": (
        "cancelar", "cancela", "cancele", "cancelamento", "cancelado", "cancelaram",
        "desistir da compra", "desistir do pedido", "desistir da encomenda",
        "desisti da compra", "desisti do pedido", "nao quero mais o pedido",
        "nao quero mais a compra",
    ),
    "pedido_errado": (
        "pedido errado", "veio errado", "produto errado", "item errado",
        "lanche errado", "produto diferente", "faltou", "item faltando",
        "veio faltando", "pedido incompleto", "veio incompleto", "mandaram outro",
        "nao foi isso que pedi",
    ),
    "atraso_entrega": (
        "atrasado", "atrasada", "atraso", "demorando", "nao chegou",
        "nao recebi", "nao entregaram", "passou do prazo", "passou da hora",
        "cade meu pedido", "cade minha comida", "cade meu lanche",
        "onde esta meu pedido", "ainda nada do pedido", "cade minha entrega",
    ),
}
_WORDS = re.compile(r"[a-z0-9]+")
_MATCHERS = {
    category: re.compile(r" (?:" + "|".join(map(re.escape, phrases)) + r")(?= )")
    for category, phrases in _RULES.items()
}


def _normalize(message: str) -> str:
    decomposed = unicodedata.normalize("NFKD", message.casefold())
    no_accents = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " " + " ".join(_WORDS.findall(no_accents)) + " "


def analyze_message(message: str) -> dict:
    normalized = _normalize(message)
    for category, matcher in _MATCHERS.items():
        if matcher.search(normalized):
            rules = CATEGORIES[category]
            return {
                "category": category,
                "priority": rules["priority"],
                "suggested_reply": rules["reply"],
            }
    return DEFAULT_RESULT.copy()
