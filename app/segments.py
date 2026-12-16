"""Regras e textos por segmento (Fase 0).

Cada segmento tem categorias, categorias sensíveis (precedência + revisão
humana), textos de boas-vindas/escopo/anti-golpe/limites, transbordo e
fora de horário próprios — clínica não é imobiliária, e nenhuma regra é
única para todos. Os textos são autorais do AtendeAI; {business_name},
{protocol}, {category_label} e {hours_label} são preenchidos pela
configuração do cliente (app/client_config.py).
"""

# Categorias base de comércio (comportamento aprovado no teste de
# 2026-12-11 — não alterar respostas sem novo teste).
COMERCIO_CATEGORIES = {
    "atraso_entrega": {"label": "atraso de entrega", "keywords": ["atrasado", "atraso", "atrasando", "demorando", "não chegou", "nao chegou", "cadê meu pedido", "cade meu pedido", "entregador", "pedido atrasado"], "priority": "alta", "reply": "Sinto muito pela demora. Vou verificar o andamento da entrega e ajudar você a encontrar uma solução."},
    "pedido_errado": {"label": "pedido errado", "keywords": ["pedido errado", "veio errado", "faltou", "item faltando", "produto errado", "produto está errado", "produto esta errado", "produto veio errado", "item errado", "não veio meu item certo", "nao veio meu item certo"], "priority": "alta", "reply": "Peço desculpas pelo ocorrido. Vou registrar o problema com seu pedido para que a equipe possa analisar e orientar a solução."},
    "pagamento": {"label": "pagamento", "keywords": ["cobrança", "cobranca", "pagamento", "pix", "cartão", "cartao", "estorno", "reembolso", "cobraram em dobro", "cobrado em dobro", "cobrança duplicada", "cobranca duplicada", "dinheiro de volta", "meu dinheiro de volta", "devolver o dinheiro"], "priority": "media", "reply": "Entendi sua dúvida sobre pagamento. Vou direcionar a solicitação para conferência dos dados e orientação sobre os próximos passos."},
    "cancelamento": {"label": "cancelamento", "keywords": ["cancelar", "cancelamento", "quero cancelar", "cancela", "cancele", "desistir da compra", "desistir", "cancelar a compra"], "priority": "media", "reply": "Posso ajudar com sua solicitação de cancelamento. Vou verificar as condições do pedido antes de confirmar qualquer ação."},
}

SEGMENTS = {
    "comercio": {
        "label": "Comércio",
        "categories": COMERCIO_CATEGORIES,
        "sensitive_categories": ("pagamento", "cancelamento"),
        "welcome": (
            "Olá! Atendimento da {business_name}. 👋\n\n"
            "Pergunte preço, disponibilidade, horário e entrega que eu respondo na hora. "
            "Pedido fechado ou problema com compra, passo para a equipe com tudo registrado.\n\n"
            "Segurança: nunca pedimos senha nem código. Pagamento só nos canais oficiais da loja.\n\n"
            "Como posso ajudar?"
        ),
        "handoff": (
            "Registrei seu pedido ({category_label}, protocolo {protocol}) e já passei para nossa equipe. "
            "O retorno é em horário comercial ({hours_label}), por este mesmo número. "
            "Não precisa enviar de novo — sua mensagem já está na fila."
        ),
        "off_hours": (
            "Obrigado pela mensagem! Nossa equipe atende {hours_label}. "
            "Eu sigo por aqui 24h para tirar dúvidas e registrar pedidos."
        ),
        "media_ack": "Recebi seu arquivo, obrigado. Ele já ficou registrado no seu atendimento (protocolo {protocol}) para a equipe conferir.",
    },
    "clinica": {
        "label": "Clínica / consultório",
        "categories": {
            "urgencia_sintoma": {"label": "urgência ou sintoma", "keywords": ["urgente", "urgência", "urgencia", "dor forte", "febre", "sangramento", "passando mal", "sintoma", "emergência", "emergencia"], "priority": "alta", "reply": "Sinto muito que você não esteja bem. Não interpreto sintomas por aqui — já estou passando seu caso para nossa equipe com prioridade. Se for emergência, procure o pronto atendimento mais próximo ou ligue 192."},
            "resultado_exame": {"label": "resultado de exame", "keywords": ["resultado do exame", "resultado de exame", "meu resultado", "laudo"], "priority": "alta", "reply": "Resultado de exame eu não interpreto nem envio sem a conferência da equipe. Já registrei e encaminhei para um atendente."},
            "agendamento": {"label": "agendamento", "keywords": ["agendar", "marcar consulta", "remarcar", "desmarcar", "confirmar consulta", "horário disponível", "horario disponivel"], "priority": "media", "reply": "Posso ajudar com o agendamento. Me diga a especialidade ou o profissional e o melhor dia e período para você, que registro e a recepção confirma."},
            "convenio_valores": {"label": "convênios e valores", "keywords": ["convênio", "convenio", "plano de saúde", "plano de saude", "valor da consulta", "preço da consulta", "preco da consulta", "particular"], "priority": "baixa", "reply": "Posso informar os convênios aceitos e os valores cadastrados. Se o seu plano não estiver na lista, a recepção confirma para você."},
            "preparo_exame": {"label": "preparo de exame", "keywords": ["preparo", "jejum", "precisa de jejum"], "priority": "baixa", "reply": "Posso passar o preparo cadastrado do exame. Se você usa medicação contínua, confirme com a equipe antes."},
            "pagamento": {"label": "pagamento", "keywords": ["cobrança", "cobranca", "pagamento", "pix", "cartão", "cartao", "estorno", "reembolso"], "priority": "media", "reply": "Entendi sua dúvida sobre pagamento. Vou direcionar para a equipe conferir os dados e orientar os próximos passos."},
            "cancelamento": {"label": "cancelamento", "keywords": ["cancelar", "cancelamento", "quero cancelar"], "priority": "media", "reply": "Posso ajudar com o cancelamento. Vou registrar e a equipe confirma as condições antes de qualquer ação."},
        },
        "sensitive_categories": ("urgencia_sintoma", "resultado_exame", "pagamento", "cancelamento"),
        "welcome": (
            "Olá! Você chegou ao atendimento da {business_name}. 😊\n\n"
            "Por aqui eu resolvo na hora: agendar, remarcar e confirmar consulta, convênios aceitos, valores, endereço e preparo de exames.\n\n"
            "Assunto de saúde (sintoma, urgência, resultado) eu não interpreto — passo direto para nossa equipe, com a conversa inteira.\n\n"
            "Segurança: a {business_name} nunca pede senha nem código por mensagem. Pagamento, só pelos canais oficiais que eu indicar aqui.\n\n"
            "Como posso ajudar?"
        ),
        "handoff": (
            "Registrei seu pedido ({category_label}, protocolo {protocol}) e já passei para nossa equipe. "
            "O retorno é em horário comercial ({hours_label}), por este mesmo número. "
            "Não precisa enviar de novo — sua mensagem já está na fila."
        ),
        "off_hours": (
            "Obrigado pela mensagem! Nossa equipe atende {hours_label}. "
            "Eu sigo por aqui 24h para agendar e tirar dúvidas. Se for urgência, procure o pronto atendimento mais próximo ou ligue 192."
        ),
        "media_ack": "Recebi seu arquivo, obrigado. Ele já ficou anexado ao seu atendimento (protocolo {protocol}) para a equipe conferir.",
    },
    "laboratorio": {
        "label": "Laboratório",
        "categories": {
            "resultado_exame": {"label": "resultado de exame", "keywords": ["resultado do exame", "resultado de exame", "meu resultado", "laudo", "resultado pronto"], "priority": "alta", "reply": "Resultado de exame eu não interpreto nem envio sem a conferência da equipe. Já registrei e encaminhei para um atendente."},
            "agendamento_coleta": {"label": "agendamento de coleta", "keywords": ["agendar coleta", "marcar coleta", "coleta domiciliar", "agendar exame", "marcar exame"], "priority": "media", "reply": "Posso ajudar a agendar sua coleta. Me diga quais exames são e o melhor dia e período, que registro e a equipe confirma."},
            "preparo_exame": {"label": "preparo de exame", "keywords": ["preparo", "jejum", "precisa de jejum", "posso comer"], "priority": "baixa", "reply": "Posso passar o preparo e o jejum cadastrados de cada exame. Se você usa medicação contínua, confirme com a equipe antes da coleta."},
            "convenio_valores": {"label": "convênios e valores", "keywords": ["convênio", "convenio", "plano de saúde", "plano de saude", "valor do exame", "preço do exame", "preco do exame", "particular"], "priority": "baixa", "reply": "Posso informar os convênios aceitos e os valores cadastrados. Se o seu plano não estiver na lista, a equipe confirma para você."},
            "pagamento": {"label": "pagamento", "keywords": ["cobrança", "cobranca", "pagamento", "pix", "cartão", "cartao", "estorno", "reembolso"], "priority": "media", "reply": "Entendi sua dúvida sobre pagamento. Vou direcionar para a equipe conferir os dados e orientar os próximos passos."},
            "cancelamento": {"label": "cancelamento", "keywords": ["cancelar", "cancelamento", "quero cancelar"], "priority": "media", "reply": "Posso ajudar com o cancelamento. Vou registrar e a equipe confirma as condições antes de qualquer ação."},
        },
        "sensitive_categories": ("resultado_exame", "pagamento", "cancelamento"),
        "welcome": (
            "Olá! Atendimento do {business_name}. 🔬\n\n"
            "Eu ajudo na hora com: agendar coleta (inclusive domiciliar), preparo e jejum de cada exame, horários das unidades, convênios e valores.\n\n"
            "Resultado de exame eu não interpreto nem envio por aqui sem a conferência da equipe — nesses casos, encaminho para um atendente.\n\n"
            "Segurança: nunca pedimos senha ou código. Desconfie de qualquer cobrança fora dos nossos canais oficiais.\n\n"
            "Qual exame você precisa fazer?"
        ),
        "handoff": (
            "Registrei seu pedido ({category_label}, protocolo {protocol}) e já passei para nossa equipe. "
            "O retorno é em horário comercial ({hours_label}), por este mesmo número. "
            "Não precisa enviar de novo — sua mensagem já está na fila."
        ),
        "off_hours": (
            "Obrigado pela mensagem! Nossa equipe atende {hours_label}. "
            "Eu sigo por aqui 24h para agendar coleta e tirar dúvidas de preparo."
        ),
        "media_ack": "Recebi seu arquivo, obrigado. Ele já ficou anexado ao seu atendimento (protocolo {protocol}) para a equipe conferir.",
    },
    "provedor": {
        "label": "Provedor de internet",
        "categories": {
            "sem_conexao": {"label": "sem conexão", "keywords": ["sem internet", "sem conexão", "sem conexao", "caiu a internet", "internet caiu", "não conecta", "nao conecta", "não consigo conectar", "nao consigo conectar", "wifi sem sinal", "wi fi sem sinal", "luz vermelha", "los", "los vermelha", "los vermelho", "luz los", "reiniciar", "reinicia", "reboot", "modem"], "priority": "alta", "reply": "Sinto muito pela queda. Vou registrar seu chamado agora; se o problema for na rede da sua rua, nossa equipe técnica assume e você acompanha pelo protocolo."},
            "internet_lenta": {"label": "internet lenta", "keywords": ["internet lenta", "conexão lenta", "conexao lenta", "conexão tá lenta", "conexao ta lenta", "muito lenta", "travando", "oscilando", "sinal fraco", "lentidão na rede", "lentidao na rede"], "priority": "media", "reply": "Entendi, internet lenta atrapalha tudo. Vou registrar e passar as verificações iniciais; persistindo, a equipe técnica assume."},
            "apn_celular": {"label": "APN do celular", "keywords": ["apn", "celular sem internet", "dados móveis", "dados moveis", "chip sem internet", "celular não tem internet", "celular nao tem internet", "configurar apn", "configurar o apn"], "priority": "media", "reply": "Entendi, celular sem internet. A configuração de APN chega por SMS automático: abra a mensagem e aplique, depois reinicie o celular. Se o SMS não chegar, registro para o atendente enviar de novo."},
            "wifi_senha": {"label": "nome e senha do Wi-Fi", "keywords": ["senha do wi-fi", "senha do wifi", "trocar a senha", "nome da rede", "mudar a senha", "configuro", "configurar wi-fi", "configurar o wi-fi", "configuração do wi-fi", "configuracao do wifi", "configurar a senha", "me passa senha wifi", "quero configurar a rede"], "priority": "baixa", "reply": "Posso ajudar com a troca de nome e senha do Wi-Fi. Por segurança, nunca me envie sua senha atual nem código de confirmação."},
            "fatura": {"label": "fatura e segunda via", "keywords": ["segunda via", "2ª via", "2a via", "fatura", "boleto", "vencimento"], "priority": "baixa", "reply": "Posso ajudar com a segunda via e o vencimento da sua fatura pelos canais oficiais. Nunca pague boleto recebido de número desconhecido."},
            "negociacao_fatura": {"label": "negociação de fatura", "keywords": ["negociar", "negociação", "negociacao", "desconto", "parcelar", "parcelamento", "condições de pagamento", "condicoes de pagamento", "renegociar"], "priority": "media", "reply": "Entendi, você quer negociar sua fatura. Temos condições padrão de negociação, mas os valores são definidos pela nossa equipe — não informo valores por aqui. Já registrei seu pedido e um atendente vai negociar com você."},
            "contestacao_cobranca": {"label": "contestação de cobrança", "keywords": ["contestação", "contestacao", "contestar", "cobrança errada", "cobranca errada", "cobrado a mais", "valor errado", "veio errada", "veio errado", "fatura errada", "cobrança indevida", "cobranca indevida", "valor incorreto", "não reconheço", "nao reconheco", "cobraram", "valor que não é meu", "valor que nao e meu", "não é meu", "nao e meu", "cobrança duplicada", "cobranca duplicada", "cobrado duas vezes"], "priority": "media", "reply": "Entendi a contestação. Para registrar, me diga: qual fatura, qual valor e o que está errado. Vou encaminhar sua contestação para análise da equipe; não prometo estorno nem ajuste."},
            "visita_tecnica": {"label": "visita técnica", "keywords": ["visita técnica", "visita tecnica", "técnico", "tecnico", "agendar visita"], "priority": "media", "reply": "Posso registrar o pedido de visita técnica. Me diga o melhor dia e período, que a equipe confirma o agendamento."},
            "pagamento": {"label": "pagamento", "keywords": ["pagamento", "pix", "cartão", "cartao", "estorno", "reembolso"], "priority": "media", "reply": "Entendi sua dúvida sobre pagamento. Vou direcionar para a equipe conferir os dados e orientar os próximos passos."},
            "cancelamento": {"label": "cancelamento", "keywords": ["cancelar", "cancelamento", "quero cancelar", "cancela", "cancele", "desistir"], "priority": "media", "reply": "Posso ajudar com sua solicitação de cancelamento. Vou registrar e a equipe confirma as condições antes de qualquer ação."},
        },
        "sensitive_categories": ("contestacao_cobranca", "negociacao_fatura", "pagamento", "cancelamento"),
        # Fluxos que pedem o nome completo (regra do call center, 14/12):
        # negociação, contestação, 2ª via e troca de senha do Wi-Fi.
        "identification_categories": ("negociacao_fatura", "contestacao_cobranca", "fatura", "wifi_senha"),
        "welcome": (
            "Olá! Você está no suporte da {business_name}. 📶\n\n"
            "Resolvo por aqui: internet lenta ou sem conexão, troca de nome e senha do Wi-Fi, segunda via de fatura, contestação de cobrança e agendamento de visita técnica.\n\n"
            "Se o problema for na rede da sua rua, registro o chamado e nossa equipe técnica assume — você acompanha pelo protocolo.\n\n"
            "Segurança: a {business_name} nunca pede sua senha nem código de confirmação. Fatura, só a que sai dos nossos canais oficiais.\n\n"
            "O que aconteceu com sua internet?"
        ),
        "handoff": (
            "Registrei seu chamado ({category_label}, protocolo {protocol}) e já passei para nossa equipe. "
            "O retorno é em horário comercial ({hours_label}), por este mesmo número, e ninguém perde o lugar na fila. "
            "Não precisa enviar de novo."
        ),
        "off_hours": (
            "Obrigado pela mensagem! Nossa equipe atende {hours_label}. "
            "Eu sigo por aqui 24h para registrar ocorrências e tirar dúvidas."
        ),
        "media_ack": "Recebi seu arquivo, obrigado. Ele já ficou anexado ao seu chamado (protocolo {protocol}) para a equipe conferir.",
    },
    "suporte_tecnico": {
        # Segmento de suporte técnico (MVP de suporte remoto, v0.11.0):
        # os 5 grupos da seção 2.2 do MVP (computador, celular,
        # impressora/scanner, rede, periféricos) como categorias de
        # triagem. Sensíveis (sempre humano): acesso remoto, alteração
        # de rede, reinício e pagamento. "sem categoria" é o fallback
        # "outros" da triagem — nenhum sintoma cai no vazio.
        "label": "Suporte técnico",
        "categories": {
            # Ordem importa na triagem (primeiro casamento vence):
            # "computador não reconhece a webcam" é periférico, não
            # computador; "celular sem internet" é celular, não rede.
            "impressora_scanner": {"label": "impressora ou scanner", "keywords": ["impressora", "scanner", "multifuncional", "não imprime", "nao imprime", "offline", "fila de impressão", "fila de impressao", "não digitaliza", "nao digitaliza"], "priority": "media", "reply": "Entendi, problema na impressora. Vou fazer umas perguntas rápidas para identificar o que aconteceu e te passar as verificações."},
            "perifericos": {"label": "periféricos", "keywords": ["webcam", "câmera", "camera", "teclado", "mouse", "headset", "fone", "monitor", "não reconhece", "nao reconhece"], "priority": "media", "reply": "Entendi, problema no periférico. Vou fazer umas perguntas rápidas para identificar o que aconteceu e te passar as verificações."},
            "celular": {"label": "celular", "keywords": ["celular", "android", "iphone", "smartphone", "celular sem internet", "sem sinal", "aplicativo não abre", "aplicativo nao abre"], "priority": "media", "reply": "Entendi, problema no celular. Vou fazer umas perguntas rápidas para identificar o que aconteceu."},
            "wifi_rede": {"label": "Wi-Fi e rede", "keywords": ["roteador", "modem", "wifi", "wi-fi", "sem internet", "não navega", "nao navega", "rede não aparece", "rede nao aparece", "sinal fraco", "luz vermelha", "los"], "priority": "alta", "reply": "Entendi, problema no Wi-Fi. Vou fazer umas perguntas rápidas para identificar se é no seu equipamento ou na rede da rua."},
            "computador": {"label": "computador", "keywords": ["computador", "notebook", "desktop", "tela azul", "não liga", "nao liga", "lento", "travando", "sem som", "windows"], "priority": "media", "reply": "Entendi, problema no computador. Vou fazer umas perguntas rápidas para identificar o que aconteceu e te passar as verificações."},
            "acesso_remoto": {"label": "acesso remoto", "keywords": ["acesso remoto", "controle remoto", "ver minha tela", "ver a tela", "acessar meu computador", "acessar o computador"], "priority": "media", "reply": "Entendi, você quer que um técnico veja sua tela. Isso é sempre com a sua autorização — já registrei e um técnico vai assumir."},
            "alteracao_rede": {"label": "alteração de rede", "keywords": ["alterar a rede", "mudar a rede", "mudar configuração", "mudar configuracao", "configuração de rede", "configuracao de rede"], "priority": "media", "reply": "Entendi, alteração na rede. Isso é sempre com a sua autorização e com um técnico — já registrei e a equipe assume."},
            "reinicio": {"label": "reinício", "keywords": ["reiniciar", "reinicia", "reboot", "reiniciar o computador", "reiniciar o modem"], "priority": "media", "reply": "Entendi, reinício. Já registrei e um técnico vai orientar o reinício com você."},
            "pagamento": {"label": "pagamento", "keywords": ["cobrança", "cobranca", "pagamento", "pix", "cartão", "cartao", "estorno", "reembolso"], "priority": "media", "reply": "Entendi sua dúvida sobre pagamento. Vou direcionar para a equipe conferir os dados e orientar os próximos passos."},
        },
        "sensitive_categories": ("acesso_remoto", "alteracao_rede", "reinicio", "pagamento"),
        "welcome": (
            "Olá! Você está no suporte técnico da {business_name}. 🛠️\n\n"
            "Eu ajudo na hora com: computador, celular, impressora, Wi-Fi e periféricos (webcam, teclado, headset). "
            "Faço umas perguntas rápidas e te passo as verificações — do mais simples ao mais invasivo.\n\n"
            "Se eu não resolver, passo tudo organizado para um técnico, sem você repetir nada.\n\n"
            "Segurança: a {business_name} nunca pede sua senha nem código de confirmação, e nunca pede para abrir o equipamento.\n\n"
            "O que aconteceu com seu equipamento?"
        ),
        "handoff": (
            "Registrei seu chamado ({category_label}, protocolo {protocol}) e já passei para nossa equipe técnica. "
            "O retorno é em horário comercial ({hours_label}), por este mesmo número, e ninguém perde o lugar na fila. "
            "Não precisa enviar de novo."
        ),
        "off_hours": (
            "Obrigado pela mensagem! Nossa equipe técnica atende {hours_label}. "
            "Eu sigo por aqui 24h para registrar ocorrências e tirar dúvidas."
        ),
        "media_ack": "Recebi seu arquivo, obrigado. Ele já ficou anexado ao seu chamado (protocolo {protocol}) para a equipe conferir.",
    },
    "imobiliaria": {
        "label": "Imobiliária",
        "categories": {
            "negociacao_proposta": {"label": "negociação e proposta", "keywords": ["proposta", "negociar", "contraproposta", "aceita quanto", "desconto no aluguel", "renegociar"], "priority": "alta", "reply": "Negociação e proposta são sempre com nosso corretor, para você não fechar nada no escuro. Já registrei seu interesse e encaminhei com a conversa inteira."},
            "cobranca_aluguel": {"label": "cobrança de aluguel", "keywords": ["aluguel atrasado", "aluguel vencido", "cobrança do aluguel", "cobranca do aluguel", "débito do aluguel", "debito do aluguel", "negociação da dívida", "negociacao da divida"], "priority": "alta", "reply": "Entendi. Cobrança e negociação de aluguel são tratadas pela nossa equipe, com os valores conferidos no seu contrato. Já registrei e encaminhei — não pague nenhum boleto que não venha dos nossos canais oficiais."},
            "segunda_via_boleto": {"label": "segunda via de boleto", "keywords": ["segunda via", "2ª via", "2a via", "boleto do aluguel", "boleto não chegou", "boleto nao chegou"], "priority": "media", "reply": "Posso ajudar com a segunda via do boleto pelos canais oficiais da imobiliária. Confira sempre o beneficiário antes de pagar: boleto de número desconhecido pode ser golpe."},
            "visita_imovel": {"label": "visita a imóvel", "keywords": ["visitar", "visita ao imóvel", "visita ao imovel", "agendar visita", "conhecer o imóvel", "conhecer o imovel", "ver o apartamento", "ver a casa"], "priority": "media", "reply": "Posso registrar seu pedido de visita. Me diga qual imóvel (código ou endereço do anúncio) e o melhor dia e período, que o corretor confirma o agendamento."},
            "financiamento_documentacao": {"label": "financiamento e documentação", "keywords": ["financiamento", "financiar", "documentação", "documentacao", "documentos para alugar", "fiador", "seguro fiança", "seguro fianca", "análise de crédito", "analise de credito"], "priority": "media", "reply": "Posso passar a lista de documentos e as formas de garantia cadastradas. Financiamento e análise de crédito são confirmados pela equipe, caso a caso — nunca envie documentos para número desconhecido."},
            "manutencao_imovel": {"label": "manutenção do imóvel", "keywords": ["vazamento", "infiltração", "infiltracao", "manutenção", "manutencao", "quebrou", "reparo"], "priority": "media", "reply": "Sinto muito pelo problema no imóvel. Vou registrar com os detalhes e passar para a equipe avaliar a manutenção. Se puder, envie uma foto por aqui."},
            "pagamento": {"label": "pagamento", "keywords": ["pagamento", "pix", "cartão", "cartao", "estorno", "reembolso", "comprovante"], "priority": "media", "reply": "Entendi sua dúvida sobre pagamento. Vou direcionar para a equipe conferir os dados e orientar os próximos passos."},
            "cancelamento": {"label": "cancelamento", "keywords": ["cancelar", "cancelamento", "rescindir", "rescisão", "rescisao", "entregar o imóvel", "entregar o imovel"], "priority": "media", "reply": "Posso ajudar com sua solicitação. Rescisão e entrega de imóvel têm condições do contrato que a equipe confirma antes de qualquer ação — já registrei seu pedido."},
        },
        "sensitive_categories": ("cobranca_aluguel", "negociacao_proposta", "pagamento", "cancelamento"),
        "welcome": (
            "Olá! Atendimento da {business_name}. 🏠\n\n"
            "Por aqui eu ajudo na hora com: agendar visita a imóvel, segunda via de boleto, documentos para alugar ou comprar, e dúvidas sobre financiamento.\n\n"
            "Negociação, proposta e cobrança de aluguel são sempre com nosso corretor e nossa equipe — eu registro e encaminho com a conversa inteira, sem fechar nada por você.\n\n"
            "Segurança: a {business_name} nunca pede senha nem código, e boleto válido só sai dos nossos canais oficiais. Desconfie de aluguel muito abaixo do preço e de pedido de depósito para número desconhecido.\n\n"
            "Você procura imóvel para alugar ou comprar?"
        ),
        "handoff": (
            "Registrei seu pedido ({category_label}, protocolo {protocol}) e já passei para nossa equipe. "
            "O retorno é em horário comercial ({hours_label}), por este mesmo número. "
            "Não precisa enviar de novo — sua mensagem já está na fila."
        ),
        "off_hours": (
            "Obrigado pela mensagem! Nossa equipe atende {hours_label}. "
            "Eu sigo por aqui 24h para registrar visitas e tirar dúvidas. Proposta e negociação, o corretor retoma no próximo horário comercial."
        ),
        "media_ack": "Recebi seu arquivo, obrigado. Ele já ficou anexado ao seu atendimento (protocolo {protocol}) para a equipe conferir. Documentos pessoais, envie só por este canal oficial.",
    },
}

DEFAULT_SEGMENT = "comercio"


def get_segment(segment: str | None) -> dict:
    """Retorna a definição do segmento; desconhecido cai no comércio."""
    return SEGMENTS.get((segment or DEFAULT_SEGMENT).strip().lower(), SEGMENTS[DEFAULT_SEGMENT])


def segment_name(segment: str | None) -> str:
    name = (segment or DEFAULT_SEGMENT).strip().lower()
    return name if name in SEGMENTS else DEFAULT_SEGMENT


def requires_identification(segment: str | None, category: str) -> bool:
    """O fluxo pede o nome completo do cliente (regra do call center).

    Segmentos sem ``identification_categories`` não pedem nome nenhum.
    """
    return category in get_segment(segment).get("identification_categories", ())
