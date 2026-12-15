"""Diagnóstico estruturado de suporte técnico (guia, sem LLM).

O AtendeAI atende por WhatsApp como um técnico de suporte: identifica o
equipamento, faz no máximo 3 perguntas curtas (uma de cada vez, só as que
mudam o próximo passo), orienta verificações seguras do mais simples ao
mais invasivo e registra tudo no chamado. Se o guia resolve, fecha o
chamado como resolvido pelo guia, com o passo que resolveu. Se não
resolve, encaminha ao técnico com o diagnóstico já organizado — a pessoa
não repete nada.

Regras duras (MVP, seção 2 — ver
``workspace/projetos-venda/atendeai-suporte-remoto-mvp.md``):
- Regras determinísticas, não LLM: o próximo passo vem de um roteiro
  fixo por (equipamento, sintoma). Sem resposta validada, vai para
  revisão humana com protocolo.
- Máximo 3 perguntas, uma de cada vez. O diálogo tem memória: a 2ª
  mensagem não repete a pergunta 1 (a pergunta pendente vive em
  ``perguntas_respostas`` com ``resposta`` nula; a verificação pendente
  vive em ``verificacoes_tentadas`` com ``resultado`` "pendente").
- Verificações seguras, do mais simples ao mais invasivo: cabo ligado,
  equipamento ligado, reiniciar o equipamento, reiniciar o computador,
  verificar na lista de dispositivos. NUNCA orientar abrir o
  equipamento, mexer em fiação interna, baixar programa de site
  desconhecido, nem digitar senha em lugar nenhum.
- Nunca pedir CPF, senha ou dado bancário; nunca prometer valor,
  desconto ou prazo.
- Os 3 fluxos do MVP primeiro (seção 6): impressora offline, Wi-Fi sem
  internet, webcam não reconhecida. Os 5 grupos da seção 2.2
  (computador, celular, impressora/scanner, rede, periféricos) têm
  roteiro genérico. Fora do MVP (servidor, Active Directory, recuperação
  de dados, remoção profunda de vírus, troca de peça): o guia não
  promete nada — abre o chamado direto para o técnico.

Este módulo NÃO toca em rede nem em WhatsApp: ele opera sobre o store
(``app/handover.py``) e devolve textos. Os endpoints vivem em
``app/main.py`` (``POST /suporte/iniciar``, ``POST /suporte/responder``).
"""

import json
import re
import unicodedata
from datetime import datetime

from app import remote as remote_module
from app.handover import EventoDuplicado

# Máximo de perguntas por atendimento (MVP, seção 2.1). Nenhum roteiro
# passa disso — os testes conferem.
MAX_PERGUNTAS = 3

# Palavras que o guia nunca escreve numa orientação. A lista é conferida
# pelos testes em todas as respostas geradas por este módulo.
TEXTO_PROIBIDO = (
    "abra o equipamento",
    "abrir o equipamento",
    "fiação interna",
    "fiacao interna",
    "baixe ",
    "baixar ",
    "digite sua senha",
    "digite a senha",
    "informe sua senha",
    "cpf",
)


def _norm(text: str) -> str:
    """Minúsculas, sem acento, espaços colapsados (para casar palavras-chave)."""
    folded = "".join(
        ch for ch in unicodedata.normalize("NFD", str(text or "").lower())
        if unicodedata.category(ch) != "Mn"
    )
    return " ".join(folded.split())


# ----------------------------------------------------------------------
# Identificação do equipamento e do sintoma (por palavras-chave)
# ----------------------------------------------------------------------

# Ordem importa: "computador não reconhece a webcam" é periférico, não
# computador; "celular sem internet" é celular, não rede.
_EQUIPAMENTOS = (
    ("impressora", ("impressora", "scanner", "multifuncional", "imprimir", "imprime", "impressao", "digitalizar", "digitaliza")),
    ("periferico", ("webcam", "camera", "teclado", "mouse", "headset", "fone", "monitor", "caixa de som")),
    ("celular", ("celular", "android", "iphone", "smartphone", "chip")),
    ("wifi_rede", ("roteador", "modem", "wifi", "internet", "rede", "ont", "los", "sinal")),
    ("computador", ("computador", "notebook", "desktop", "tela azul", "windows")),
)

_EQUIPAMENTO_LABEL = {
    "impressora": "impressora",
    "periferico": "periférico",
    "celular": "celular",
    "wifi_rede": "rede Wi-Fi",
    "computador": "computador",
}

# Modelos conhecidos (exemplos do MVP, seção 6). Só o que está aqui é
# reconhecido — o resto fica com o modelo vazio ("não informado").
MODELOS_CONHECIDOS = {
    "hp deskjet 2776": "HP DeskJet 2776",
    "deskjet 2776": "HP DeskJet 2776",
    "tp-link archer c6": "TP-Link Archer C6",
    "archer c6": "TP-Link Archer C6",
    "logitech c270": "Logitech C270",
    "c270": "Logitech C270",
}

_MARCAS = ("hp", "epson", "canon", "logitech", "tp-link", "multilaser", "samsung", "lenovo", "dell", "asus", "acer")


def extrair_modelo(texto: str) -> str:
    """Modelo conhecido na mensagem (ou "" quando não dá para saber)."""
    normalizado = _norm(texto)
    for chave, modelo in MODELOS_CONHECIDOS.items():
        if chave in normalizado:
            return modelo
    return ""


def extrair_marca(texto: str) -> str:
    normalizado = _norm(texto)
    for marca in _MARCAS:
        if re.search(rf"\b{re.escape(marca)}\b", normalizado):
            return marca.upper()
    return ""


def identificar_equipamento(texto: str) -> tuple[str, str]:
    """Devolve (grupo, sintoma). Sem casamento, ("" , "")."""
    normalizado = _norm(texto)
    grupo = ""
    for candidato, palavras in _EQUIPAMENTOS:
        if any(palavra in normalizado for palavra in palavras):
            grupo = candidato
            break
    if not grupo:
        return "", ""
    if grupo == "impressora":
        if "fila" in normalizado or "travad" in normalizado:
            return grupo, "fila_travada"
        if "digitaliz" in normalizado or "scanner" in normalizado:
            return grupo, "nao_digitaliza"
        return grupo, "offline"
    if grupo == "wifi_rede":
        if "nao aparece" in normalizado or "rede sumiu" in normalizado or "sumiu" in normalizado:
            return grupo, "rede_nao_aparece"
        if "senha" in normalizado:
            return grupo, "senha_nao_aceita"
        if "sinal fraco" in normalizado or "lenta" in normalizado:
            return grupo, "sinal_fraco"
        return grupo, "sem_internet"
    if grupo == "celular":
        if "sem sinal" in normalizado or "sem rede" in normalizado:
            return grupo, "sem_sinal"
        if "aplicativo" in normalizado or "app " in normalizado or "nao abre" in normalizado:
            return grupo, "app_nao_abre"
        return grupo, "sem_internet"
    if grupo == "computador":
        if "nao liga" in normalizado or "não liga" in texto.lower():
            return grupo, "nao_liga"
        if "tela azul" in normalizado:
            return grupo, "tela_azul"
        if "lento" in normalizado or "travando" in normalizado:
            return grupo, "lento"
        if "sem som" in normalizado:
            return grupo, "sem_som"
        return grupo, "sem_resposta"
    return grupo, "nao_reconhecido"


# Fora do MVP (seção 2.2): o guia não promete nada disso. Casou uma
# destas, o chamado vai direto para o técnico, sem perguntas.
FORA_DO_ESCOPO = (
    "servidor",
    "active directory",
    "recuperar dados",
    "recuperacao de dados",
    "remover virus",
    "virus",
    "trocar peca",
    "troca de peca",
    "trocar a peca",
    "placa mae",
    "hd queimado",
    "fonte queimada",
)

# ----------------------------------------------------------------------
# Roteiros: perguntas, verificações, diagnóstico de escalonamento
# ----------------------------------------------------------------------

_ROTEIROS = {
    # Fluxo 1 do MVP (seção 6): impressora offline.
    ("impressora", "offline"): {
        "perguntas": [
            "Ela aparece na lista de impressoras do computador?",
            "O cabo está conectado dos dois lados e a impressora está ligada?",
        ],
        "verificacoes": [
            "Desligue a impressora, espere 10 segundos e ligue de novo. Depois me diga se ela apareceu na lista.",
            "Reinicie o computador uma vez e veja se a impressora aparece.",
        ],
        "diagnostico": "Provável driver ou porta USB — próximo passo sugerido: reinstalar o driver ou sessão remota em modo de visualização.",
        "oferecer_remoto": True,
    },
    ("impressora", "fila_travada"): {
        "perguntas": [
            "Quantos documentos estão parados na fila de impressão?",
            "A impressora está ligada e com papel?",
        ],
        "verificacoes": [
            "Cancele os documentos parados na fila de impressão e tente imprimir de novo.",
            "Desligue a impressora, espere 10 segundos, ligue de novo e tente imprimir.",
        ],
        "diagnostico": "Provável fila de impressão travada ou driver — próximo passo sugerido: limpar a fila ou sessão remota em modo de visualização.",
        "oferecer_remoto": True,
    },
    ("impressora", "nao_digitaliza"): {
        "perguntas": [
            "O scanner aparece na lista de dispositivos do computador?",
            "A luz do scanner acende quando você abre a tampa?",
        ],
        "verificacoes": [
            "Desligue o scanner, espere 10 segundos e ligue de novo.",
            "Reinicie o computador com o scanner ligado e tente digitalizar de novo.",
        ],
        "diagnostico": "Provável driver do scanner ou porta USB — próximo passo sugerido: sessão remota em modo de visualização.",
        "oferecer_remoto": True,
    },
    # Fluxo 2 do MVP (seção 6): Wi-Fi conectado sem internet.
    ("wifi_rede", "sem_internet"): {
        "perguntas": [
            "É só no celular ou no notebook também não navega?",
            "A luz de internet do roteador está acesa, apagada ou piscando vermelha?",
        ],
        "verificacoes": [
            "Desligue o roteador da tomada, espere 30 segundos e ligue de novo. Me avise quando a luz mudar.",
        ],
        "diagnostico": "Reinício do roteador não resolveu — próximo passo sugerido: técnico verifica o sinal.",
        "diagnostico_rede_externa": "Provável falha no sinal da fibra ou na rede da rua — fora do alcance do guia.",
        "oferecer_remoto": True,
    },
    ("wifi_rede", "rede_nao_aparece"): {
        "perguntas": [
            "A rede não aparece em nenhum aparelho ou só em um deles?",
            "As luzes do roteador estão acesas?",
        ],
        "verificacoes": [
            "Desligue o roteador da tomada, espere 30 segundos e ligue de novo. Veja se a rede volta a aparecer.",
        ],
        "diagnostico": "Reinício do roteador não resolveu — próximo passo sugerido: técnico verifica o roteador.",
        "oferecer_remoto": True,
    },
    ("wifi_rede", "sinal_fraco"): {
        "perguntas": [
            "O sinal é fraco em toda a casa ou só longe do roteador?",
        ],
        "verificacoes": [
            "Aproxime o aparelho do roteador e veja se o sinal melhora.",
            "Desligue o roteador da tomada, espere 30 segundos e ligue de novo.",
        ],
        "diagnostico": "Sinal fraco mesmo perto do roteador — próximo passo sugerido: técnico avalia a cobertura.",
        "oferecer_remoto": True,
    },
    ("wifi_rede", "senha_nao_aceita"): {
        "perguntas": [
            "A rede aparece na lista e só não conecta, ou a rede nem aparece?",
        ],
        "verificacoes": [
            "Desligue o Wi-Fi do aparelho, espere 10 segundos e ligue de novo.",
        ],
        "diagnostico": "Rede aparece mas não conecta — próximo passo sugerido: técnico confere a configuração do roteador com o cliente.",
        "oferecer_remoto": False,
    },
    # Fluxo 3 do MVP (seção 6): webcam não reconhecida.
    ("periferico", "nao_reconhecido"): {
        "perguntas": [
            "Ela aparece na lista de câmeras do aplicativo? E a luzinha dela acende quando você abre o aplicativo?",
        ],
        "verificacoes": [
            "Troque para uma porta USB de trás do computador e veja se a luz acende.",
            "Reinicie o computador com a webcam ligada e abra o aplicativo de novo.",
        ],
        "diagnostico": "Webcam não reconhecida mesmo após troca de porta e reinício — próximo passo sugerido: sessão remota em modo de visualização.",
        "oferecer_remoto": True,
    },
    # Roteiros genéricos (5 grupos da seção 2.2).
    ("computador", "nao_liga"): {
        "perguntas": [
            "A luz do computador acende quando você aperta o botão de ligar?",
            "O cabo de energia está bem conectado na tomada e no computador?",
        ],
        "verificacoes": [
            "Confira se o cabo de energia está firme dos dois lados e tente ligar de novo.",
            "Troque a tomada e tente ligar de novo.",
        ],
        "diagnostico": "Computador não liga mesmo com energia conferida — próximo passo sugerido: técnico avalia no local.",
        "oferecer_remoto": False,
    },
    ("computador", "lento"): {
        "perguntas": [
            "O computador ficou lento de repente ou foi piorando aos poucos?",
            "Ele trava em tudo ou só em um programa?",
        ],
        "verificacoes": [
            "Feche os programas abertos e reinicie o computador.",
        ],
        "diagnostico": "Lentidão persistente após reinício — próximo passo sugerido: técnico avalia com sessão remota.",
        "oferecer_remoto": True,
    },
    ("computador", "tela_azul"): {
        "perguntas": [
            "A tela azul aparece ao ligar ou depois de um tempo usando?",
            "Aparece alguma mensagem na tela azul?",
        ],
        "verificacoes": [
            "Reinicie o computador e veja se a tela azul volta.",
        ],
        "diagnostico": "Tela azul recorrente — próximo passo sugerido: técnico avalia com sessão remota.",
        "oferecer_remoto": True,
    },
    ("computador", "sem_som"): {
        "perguntas": [
            "O som não sai em nenhum programa ou só em um deles?",
            "O volume está no máximo e o aparelho de som está ligado?",
        ],
        "verificacoes": [
            "Confira o volume e reinicie o computador.",
        ],
        "diagnostico": "Sem som após verificação de volume e reinício — próximo passo sugerido: técnico avalia com sessão remota.",
        "oferecer_remoto": True,
    },
    ("computador", "sem_resposta"): {
        "perguntas": [
            "O computador liga e mostra alguma coisa na tela?",
            "O problema começou depois de alguma mudança, como uma atualização ou um programa novo?",
            "Ele faz algum barulho ou mostra alguma mensagem de erro?",
        ],
        "verificacoes": [
            "Reinicie o computador e veja se o problema continua.",
            "Confira se os cabos estão bem conectados.",
        ],
        "diagnostico": "Problema no computador sem causa aparente após as verificações — próximo passo sugerido: técnico avalia com sessão remota.",
        "oferecer_remoto": True,
    },
    ("celular", "sem_internet"): {
        "perguntas": [
            "O celular conecta no Wi-Fi mas não navega, ou nem conecta?",
            "Outros aparelhos na mesma rede navegam normalmente?",
        ],
        "verificacoes": [
            "Desligue o Wi-Fi do celular, espere 10 segundos e ligue de novo.",
            "Reinicie o celular e tente navegar de novo.",
        ],
        "diagnostico": "Celular sem internet mesmo após reinício — próximo passo sugerido: técnico confere a configuração.",
        "oferecer_remoto": False,
    },
    ("celular", "sem_sinal"): {
        "perguntas": [
            "O chip está bem encaixado e o celular mostra alguma barrinha de sinal?",
        ],
        "verificacoes": [
            "Ative e desative o modo avião e veja se o sinal volta.",
            "Reinicie o celular.",
        ],
        "diagnostico": "Celular sem sinal após as verificações — próximo passo sugerido: técnico confere o chip e a linha.",
        "oferecer_remoto": False,
    },
    ("celular", "app_nao_abre"): {
        "perguntas": [
            "É só um aplicativo ou vários?",
            "O aplicativo fecha sozinho ou mostra alguma mensagem?",
        ],
        "verificacoes": [
            "Feche o aplicativo e abra de novo.",
            "Reinicie o celular e abra o aplicativo de novo.",
        ],
        "diagnostico": "Aplicativo não abre após reinício — próximo passo sugerido: técnico avalia.",
        "oferecer_remoto": False,
    },
}

# Roteiro genérico por grupo (sintoma sem roteiro próprio).
_ROTEIRO_GENERICO = {
    "impressora": {
        "perguntas": [
            "A impressora está ligada e com papel?",
            "Ela aparece na lista de impressoras do computador?",
        ],
        "verificacoes": [
            "Desligue a impressora, espere 10 segundos e ligue de novo.",
            "Reinicie o computador e veja se a impressora aparece.",
        ],
        "diagnostico": "Problema na impressora sem causa aparente após as verificações — próximo passo sugerido: técnico avalia.",
        "oferecer_remoto": True,
    },
    "wifi_rede": {
        "perguntas": [
            "O problema é em um aparelho só ou em todos?",
            "As luzes do roteador estão acesas?",
        ],
        "verificacoes": [
            "Desligue o roteador da tomada, espere 30 segundos e ligue de novo.",
        ],
        "diagnostico": "Problema na rede após reinício do roteador — próximo passo sugerido: técnico verifica o sinal.",
        "oferecer_remoto": True,
    },
    "periferico": {
        "perguntas": [
            "O aparelho está bem conectado e a luz dele acende?",
            "Ele aparece na lista de dispositivos do computador?",
        ],
        "verificacoes": [
            "Troque a porta USB e veja se o computador reconhece.",
            "Reinicie o computador com o aparelho conectado.",
        ],
        "diagnostico": "Periférico não reconhecido após troca de porta e reinício — próximo passo sugerido: sessão remota em modo de visualização.",
        "oferecer_remoto": True,
    },
    "computador": _ROTEIROS[("computador", "sem_resposta")],
    "celular": _ROTEIROS[("celular", "sem_internet")],
}


def roteiro_para(grupo: str, sintoma: str) -> dict:
    """Roteiro do (grupo, sintoma); genérico do grupo quando não há um próprio."""
    roteiro = _ROTEIROS.get((grupo, sintoma)) or _ROTEIRO_GENERICO.get(grupo)
    if roteiro is None:
        raise ValueError(f"sem roteiro para o grupo {grupo!r}")
    assert len(roteiro["perguntas"]) <= MAX_PERGUNTAS, "roteiro com mais de 3 perguntas"
    return roteiro


# ----------------------------------------------------------------------
# Interpretação determinística das respostas
# ----------------------------------------------------------------------

_NAO = ("não", "nao", "nem", "nunca", "não aparece", "nao aparece", "não acende", "nao acende", "apagada", "apagado")
_RESOLVEU = ("voltou", "apareceu", "funcionou", "resolveu", "agora sim", "agora foi", "deu certo", "imprimindo", "navegando", "reconheceu", "agora aparece", "tá funcionando", "ta funcionando", "está funcionando", "esta funcionando")
# Negações da própria expressão positiva — "não deu certo" contém
# "deu certo" e "não está funcionando" contém "está funcionando":
# sem elas aqui, a negação seria lida como confirmação. (Os termos
# com acento são mantidos por legibilidade; _norm tira o acento e só
# as formas sem acento casam de fato.)
_NAO_RESOLVEU = ("continua", "não voltou", "nao voltou", "não apareceu", "nao apareceu", "não funcionou", "nao funcionou", "mesma coisa", "ainda não", "ainda nao", "não resolveu", "nao resolveu", "não foi", "nao foi", "sem aparecer", "continua sem",
                 "não deu certo", "nao deu certo", "não está funcionando", "nao esta funcionando",
                 "não tá funcionando", "nao ta funcionando", "não reconheceu", "nao reconheceu",
                 "não está imprimindo", "nao esta imprimindo", "não está navegando", "nao esta navegando")


def _contem(normalizado: str, termos: tuple[str, ...]) -> bool:
    return any(termo in normalizado for termo in termos)


def _resposta_resolveu(texto: str) -> bool | None:
    """True = resolveu; False = não resolveu; None = ambíguo.

    Ambíguo é registrado com o texto cru e tratado como "não resolveu"
    (o técnico vê o que a pessoa disse, no chamado).

    Ordem importa: "não apareceu" contém "apareceu" — a negação é
    checada primeiro, senão todo "não apareceu" viraria "resolveu".
    """
    normalizado = _norm(texto)
    if _contem(normalizado, _NAO_RESOLVEU):
        return False
    if _contem(normalizado, _RESOLVEU):
        return True
    if _contem(normalizado, _NAO):
        return False
    return None


def _respostas_mencionam_luz_vermelha(perguntas_respostas: list[dict]) -> bool:
    """A pessoa disse que a luz está vermelha? (fluxo 2: rede externa)."""
    for item in perguntas_respostas:
        if "vermelh" in _norm(item.get("resposta") or ""):
            return True
    return False


# ----------------------------------------------------------------------
# Estado do diálogo (persistido nas colunas de diagnóstico do ticket)
# ----------------------------------------------------------------------

def _carregar_json(valor: str | None) -> list:
    try:
        parsed = json.loads(valor or "[]")
    except (ValueError, TypeError):
        return []
    return parsed if isinstance(parsed, list) else []


def _pendente(ticket: dict) -> tuple[str, str] | None:
    """O que o diálogo espera da pessoa: ("pergunta", texto) ou
    ("verificacao", texto). None quando não há nada pendente."""
    for item in _carregar_json(ticket.get("perguntas_respostas")):
        if item.get("resposta") is None:
            return "pergunta", item["pergunta"]
    for item in _carregar_json(ticket.get("verificacoes_tentadas")):
        if item.get("resultado") == "pendente":
            return "verificacao", item["verificacao"]
    return None


def _repetir_pendente(ticket: dict) -> dict:
    """Resposta idempotente de uma reentrega: devolve a pergunta ou
    verificação pendente SEM mudar nada no chamado."""
    pendente = _pendente(ticket)
    texto = pendente[1] if pendente else (
        f"Seu chamado {ticket['protocol']} já está com tudo que você me disse — não precisa repetir.")
    return {"reply": texto, "protocol": ticket["protocol"],
            "equipamento": ticket.get("equipamento") or "", "sintoma": ticket.get("sintoma") or "",
            "categoria": ticket["category"]}


def _salvar(store, protocol: str, **campos) -> dict:
    return store.set_diagnostico(protocol, **campos)


def _resumo_tentativas(ticket: dict) -> str:
    """Lista curta do que já foi tentado (para a mensagem de escalonamento)."""
    feitas = []
    for item in _carregar_json(ticket.get("verificacoes_tentadas")):
        feitas.append(item["verificacao"].split(".")[0].strip().lower())
    perguntas = [f"{p['pergunta']} {p.get('resposta') or ''}".strip() for p in _carregar_json(ticket.get("perguntas_respostas"))]
    partes = [p for p in perguntas if p] + feitas
    return "; ".join(partes)


# ----------------------------------------------------------------------
# Fluxo do diálogo
# ----------------------------------------------------------------------

def iniciar(store, *, number: str, message: str, client_id: str = "default", now: datetime | None = None,
            message_id: str | None = None) -> dict:
    """Abre o diálogo: identifica equipamento e sintoma, cria o chamado
    e faz a primeira pergunta (ou encaminha direto, se fora do escopo).

    ``message_id`` é o id do evento na Evolution: uma reentrega da
    mensagem que abriu o chamado não reabre nada.

    Devolve {"reply", "protocol", "equipamento", "sintoma", "categoria"}.
    """
    now = now or datetime.now()
    if message_id:
        existente = store.find_ticket_by_message_id(message_id, client_id)
        if existente is not None and existente.get("customer_number") == number:
            ativo = store.find_active_diagnostico(number, client_id)
            if ativo is not None and ativo["protocol"] == existente["protocol"]:
                # Reentrega com o guia em andamento: o responder trata.
                return responder(store, number=number, message=message, client_id=client_id,
                                 now=now, message_id=message_id)
            # Chamado já encerrado: a reentrega não reabre nada.
            return {"reply": (f"Seu chamado {existente['protocol']} já foi registrado — não precisa repetir."),
                    "protocol": existente["protocol"], "equipamento": existente.get("equipamento") or "",
                    "sintoma": existente.get("sintoma") or "", "categoria": existente["category"]}
    grupo, sintoma = identificar_equipamento(message)
    if not grupo:
        grupo, sintoma = "computador", "sem_resposta"
    categoria = {
        "impressora": "impressora_scanner",
        "periferico": "perifericos",
        "celular": "celular",
        "wifi_rede": "wifi_rede",
        "computador": "computador",
    }[grupo]
    modelo = extrair_modelo(message)
    marca = extrair_marca(message)
    equipamento = _EQUIPAMENTO_LABEL[grupo]
    # A marca só entra no equipamento quando o modelo não a traz
    # ("impressora HP DeskJet 2776", não "impressora HP HP DeskJet 2776").
    if marca and marca.lower() not in (modelo or "").lower():
        equipamento = f"{equipamento} {marca}"

    ticket = store.create_ticket(
        customer_number=number,
        category=categoria,
        message=message,
        suggested_reply="",
        review_reason="Diagnóstico de suporte técnico (guia)",
        client_id=client_id,
        message_id=message_id,
        now=now,
    )
    protocol = ticket["protocol"]

    # Fora do MVP: sem perguntas, sem promessa — direto para o técnico.
    if _contem(_norm(message), FORA_DO_ESCOPO):
        diagnostico = "Fora do alcance do guia — precisa de técnico."
        _salvar(store, protocol, equipamento=equipamento, modelo=modelo, sintoma=sintoma,
                diagnostico=diagnostico, suporte_status="aguardando_tecnico", now=now)
        return {
            "reply": (
                f"Entendi. Isso precisa de um técnico — registrei seu chamado "
                f"({protocol}) com tudo que você me disse, e a equipe assume. "
                "Não vou prometer solução por aqui: o técnico vai avaliar e retornar por este número."
            ),
            "protocol": protocol, "equipamento": equipamento, "sintoma": sintoma, "categoria": categoria,
        }

    roteiro = roteiro_para(grupo, sintoma)
    primeira = roteiro["perguntas"][0]
    _salvar(store, protocol, equipamento=equipamento, modelo=modelo, sintoma=sintoma,
            perguntas_respostas=[{"pergunta": primeira, "resposta": None}],
            suporte_status="aberto", now=now)
    saudacao = f"Entendi — {equipamento} {modelo + ' ' if modelo else ''}com problema. "
    return {
        "reply": saudacao + primeira,
        "protocol": protocol, "equipamento": equipamento, "sintoma": sintoma, "categoria": categoria,
    }


def _encaminhar(store, ticket: dict, roteiro: dict, now: datetime) -> str:
    """Fecha o guia sem resolver: diagnóstico organizado no chamado,
    status aguardando técnico, oferta de sessão remota quando ajuda."""
    perguntas = _carregar_json(ticket.get("perguntas_respostas"))
    externo = _respostas_mencionam_luz_vermelha(perguntas)
    if externo and roteiro.get("diagnostico_rede_externa"):
        diagnostico = roteiro["diagnostico_rede_externa"]
    else:
        diagnostico = roteiro["diagnostico"]
    _salvar(store, ticket["protocol"], diagnostico=diagnostico, suporte_status="aguardando_tecnico", now=now)
    tentativas = _resumo_tentativas(store.get_ticket(ticket["protocol"]))
    reply = (
        f"Não consegui resolver por aqui. Seu chamado {ticket['protocol']} já está com "
        f"tudo que tentamos ({tentativas}). {diagnostico} O técnico vai assumir."
    )
    # Rede externa (luz vermelha, falha massiva): não há o que ver na
    # tela do cliente — sem oferta de sessão remota (fluxo 2 do MVP).
    if roteiro.get("oferecer_remoto") and not externo:
        if remote_module.maybe_offer_remote(ticket["protocol"], ticket["category"], ticket["message"], now=now):
            reply = f"{reply}\n\n{remote_module.OFFER_TEXT}"
    return reply


def _resolver_pelo_guia(store, ticket: dict, verificacao: str, now: datetime) -> str:
    """Confirma com a pessoa e fecha o chamado como resolvido pelo guia."""
    diagnostico = f"Resolvido pelo guia: {verificacao}"
    _salvar(store, ticket["protocol"], diagnostico=diagnostico, suporte_status="resolvido",
            resolucao="guia", passo_resolucao=verificacao, now=now)
    store.update_status(ticket["protocol"], "resolvido", now=now)
    return (
        "Que bom! Vou fechar seu chamado como resolvido — o passo que "
        f"resolveu foi: {verificacao} Se voltar a falhar, é só chamar."
    )


def responder(store, *, number: str, message: str, client_id: str = "default", now: datetime | None = None,
              message_id: str | None = None) -> dict:
    """Avança o diagnóstico do chamado ativo deste número.

    Sem chamado ativo, abre um novo (mesmo comportamento do iniciar).
    Com o chamado já com o técnico, não cria outro — só informa.
    ``message_id`` é o id do evento na Evolution: uma reentrega não
    avança o diálogo (a gravação do evento e a atualização do estado
    acontecem na mesma transação — ver set_diagnostico).
    Devolve {"reply", "protocol", ...}.
    """
    now = now or datetime.now()
    ativo = store.find_active_diagnostico(number, client_id)
    if ativo is None:
        return iniciar(store, number=number, message=message, client_id=client_id, now=now,
                       message_id=message_id)
    if (ativo.get("suporte_status") or "") in ("aguardando_tecnico", "em_atendimento"):
        return {
            "reply": (
                f"Seu chamado {ativo['protocol']} já está na fila com o técnico — "
                "não precisa repetir nada, ele tem tudo que conversamos."
            ),
            "protocol": ativo["protocol"], "equipamento": ativo.get("equipamento") or "",
            "sintoma": ativo.get("sintoma") or "", "categoria": ativo["category"],
        }
    # Reentrega: o evento já foi processado — devolve a pendência sem avançar.
    if message_id and store.has_event(message_id, client_id):
        return _repetir_pendente(ativo)

    # O grupo/sintoma do chamado manda; a mensagem nova só responde.
    grupo = (ativo.get("equipamento") or "").split()[0]
    grupo_chave = {
        "impressora": "impressora", "periférico": "periferico", "celular": "celular",
        "rede": "wifi_rede", "computador": "computador",
    }.get(grupo, "computador")
    roteiro = roteiro_para(grupo_chave, ativo.get("sintoma") or "sem_resposta")
    protocol = ativo["protocol"]
    pendente = _pendente(ativo)

    if pendente is None:
        # Sem nada pendente e sem resolução: o guia já tentou tudo.
        return {"reply": _encaminhar(store, ativo, roteiro, now), "protocol": protocol,
                "equipamento": ativo.get("equipamento") or "", "sintoma": ativo.get("sintoma") or "",
                "categoria": ativo["category"]}

    try:
        tipo, texto_pendente = pendente
        if tipo == "pergunta":
            perguntas = _carregar_json(ativo.get("perguntas_respostas"))
            for item in perguntas:
                if item.get("resposta") is None:
                    item["resposta"] = message.strip()
                    break
            respondidas = sum(1 for item in perguntas if item.get("resposta") is not None)
            if respondidas < len(roteiro["perguntas"]):
                proxima = roteiro["perguntas"][respondidas]
                perguntas.append({"pergunta": proxima, "resposta": None})
                _salvar(store, protocol, perguntas_respostas=perguntas, now=now,
                        event_message_id=message_id, event_client_id=client_id)
                return {"reply": proxima, "protocol": protocol,
                        "equipamento": ativo.get("equipamento") or "", "sintoma": ativo.get("sintoma") or "",
                        "categoria": ativo["category"]}
            # Perguntas esgotadas: primeira verificação.
            primeira = roteiro["verificacoes"][0]
            verificacoes = [{"verificacao": primeira, "resultado": "pendente"}]
            _salvar(store, protocol, perguntas_respostas=perguntas, verificacoes_tentadas=verificacoes, now=now,
                    event_message_id=message_id, event_client_id=client_id)
            return {"reply": primeira, "protocol": protocol,
                    "equipamento": ativo.get("equipamento") or "", "sintoma": ativo.get("sintoma") or "",
                    "categoria": ativo["category"]}

        # Pendente é uma verificação: a pessoa respondeu o que aconteceu.
        verificacoes = _carregar_json(ativo.get("verificacoes_tentadas"))
        resolveu = _resposta_resolveu(message)
        for item in verificacoes:
            if item.get("resultado") == "pendente":
                item["resultado"] = "resolveu" if resolveu else "nao_resolveu"
                item["detalhe"] = message.strip()
                verificacao_atual = item["verificacao"]
                break
        _salvar(store, protocol, verificacoes_tentadas=verificacoes, now=now,
                event_message_id=message_id, event_client_id=client_id)
        if resolveu:
            return {"reply": _resolver_pelo_guia(store, store.get_ticket(protocol), verificacao_atual, now),
                    "protocol": protocol, "equipamento": ativo.get("equipamento") or "",
                    "sintoma": ativo.get("sintoma") or "", "categoria": ativo["category"]}
        feitas = sum(1 for item in verificacoes if item.get("resultado") != "pendente")
        if feitas < len(roteiro["verificacoes"]):
            proxima = roteiro["verificacoes"][feitas]
            verificacoes.append({"verificacao": proxima, "resultado": "pendente"})
            _salvar(store, protocol, verificacoes_tentadas=verificacoes, now=now)
            return {"reply": proxima, "protocol": protocol,
                    "equipamento": ativo.get("equipamento") or "", "sintoma": ativo.get("sintoma") or "",
                    "categoria": ativo["category"]}
        return {"reply": _encaminhar(store, store.get_ticket(protocol), roteiro, now), "protocol": protocol,
                "equipamento": ativo.get("equipamento") or "", "sintoma": ativo.get("sintoma") or "",
                "categoria": ativo["category"]}

    except EventoDuplicado:
        # Corrida entre duas entregas do mesmo evento: a primeira
        # gravou, a segunda não muda nada.
        return _repetir_pendente(ativo)
