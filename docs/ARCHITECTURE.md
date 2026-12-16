# Arquitetura e decisões técnicas

## Visão geral

Na versão 0.5.0, o AtendeAI é uma API monolítica pequena construída com FastAPI. A separação por módulos mantém as responsabilidades simples e explícitas. O MVP de WhatsApp (branch `feat/whatsapp-evolution-mvp`) adiciona o adaptador `app/whatsapp.py`, que recebe eventos da Evolution API e devolve as respostas do orquestrador.

```text
WhatsApp
    |
    v
Evolution API + assinador              Cliente HTTP
    |                                       |
    v                                       v
POST /webhooks/whatsapp              FastAPI (app/main.py)
    | (BackgroundTasks)                       |
    v                                         v
Orquestrador (app/agents/orchestrator.py)  Triagem / FAQ
    |                                       (app/triage.py, app/faq.py)
    +--> customer -> research -> executor -> supervisor
    |                                       |
    +--> LLM opcional (app/llm.py)           v
    |                                  data/faq.json
    v
POST /message/sendText (Evolution API)
```

## Responsabilidades

- `app/main.py`: cria a aplicação, define os modelos de entrada e expõe as rotas HTTP.
- `app/triage.py`: aplica regras de palavras-chave para definir categoria, prioridade e texto sugerido. Categorias sensíveis (pagamento, cancelamento) têm precedência sobre as demais, para que uma mensagem com dois problemas não perca a trava de segurança.
- `app/faq.py`: normaliza o texto, carrega o arquivo JSON e calcula sobreposição de termos.
- `app/assistant.py`: combina triagem e busca FAQ e sinaliza casos que precisam de revisão humana. A busca usa a pergunta real do cliente; a consulta curta da categoria só entra como fallback.
- `app/agents/`: pipeline multiagente — customer (triagem), research (FAQ), executor (bloqueia ações sensíveis) e supervisor (decide revisão humana), coordenados por `orchestrator.py`.
- `app/llm.py`: resposta opcional via LLM (Gemini por httpx, Anthropic por SDK opcional), com fallback determinístico para FAQ ou regras quando não há chave, a API falha ou a resposta é inválida. O LLM só redige; nunca decide segurança.
- `app/evolution_signer.py` roda separado, na rede interna `eventos`. Recebe `POST /events/evolution`, valida o token da origem e a instância e encaminha os bytes originais assinados com HMAC-SHA256. A [configuração por instância](WHATSAPP_MVP.md#3-entregar-eventos-assinados-ao-atendeai) fica na Evolution.
- `app/whatsapp.py` autentica o corpo de `POST /webhooks/whatsapp`, reserva a mensagem no SQLite e agenda em `BackgroundTasks` o envio por `POST /message/sendText/{instance}`.
- `data/faq.json`: contém conteúdo demonstrativo editável.
- `tests/`: verifica os comportamentos essenciais, incluindo o webhook com envio simulado.

## Fluxo de triagem

1. O cliente envia uma mensagem para `POST /analyze`.
2. Pydantic valida o tamanho mínimo e máximo do texto.
3. A função `analyze_message` procura palavras-chave — primeiro nas categorias sensíveis (pagamento, cancelamento), depois nas demais.
4. A API devolve categoria, prioridade e resposta sugerida.
5. Se nenhuma regra corresponder, a mensagem recebe a categoria `outros`.

## Fluxo da FAQ

1. O cliente envia termos pela query string `q` em `GET /faq`.
2. A consulta e o conteúdo da FAQ são normalizados: minúsculas, sem acentos e sem pontuação.
3. Palavras comuns são removidas da consulta.
4. O sistema calcula a proporção de termos da consulta encontrados na pergunta ou resposta.
5. Resultados abaixo do limiar de 0,60 são descartados e os demais são ordenados pela pontuação.

A pontuação é uma medida heurística de correspondência lexical, não uma probabilidade nem uma avaliação semântica.

## Fluxo de atendimento combinado (`POST /assist` e `POST /orchestrate`)

1. A API valida a mensagem recebida.
2. A triagem identifica categoria e prioridade por palavras-chave (sensíveis primeiro).
3. A FAQ é buscada com a pergunta real do cliente; se não houver correspondência, usa-se a consulta curta da categoria como fallback.
4. O orquestrador coordena os quatro agentes; o executor bloqueia ações sensíveis e o supervisor decide revisão humana.
5. Se houver chave de LLM, ele redige a resposta com a FAQ como único contexto; senão, vale o fallback (FAQ quando seguro, senão resposta por regras).
6. A API retorna a resposta candidata e indica revisão humana para pagamentos, cancelamentos ou ausência de correspondência adequada.

Essa indicação é apenas informativa: não existe fila de atendimento nem encaminhamento real nesta versão.

## Fluxo do WhatsApp (MVP, Evolution API)

1. Um emissor confiável autentica a origem e assina o corpo da Evolution conforme o [contrato do webhook](WHATSAPP_MVP.md).
2. O receptor valida o HMAC antes de interpretar o JSON. Descarta eventos alheios, mensagens próprias e grupos. Aceita texto ou mídia com `data.key.id`.
3. O SQLite reserva o par cliente e ID do evento antes do HTTP 200. Reentregas recebem `ignored` com motivo `duplicate`.
4. A primeira entrega agenda o atendimento em `BackgroundTasks`. O histórico e a pendência de envio são gravados na mesma transação SQLite. Uma interrupção entre a reserva de entrada e a composição ainda requer verificação operacional.
5. O envio inicial e o monitor do ciclo de vida da API usam `app/outbox.py`. Cada tentativa reserva a resposta antes da chamada ao conector e grava o resultado depois. O monitor retoma as pendências sem executar o atendimento novamente. Veja os [prazos e limites de recuperação](WHATSAPP_MVP.md#recuperação-automática-de-respostas).

## Decisões e trade-offs

- **FAQ em JSON:** reduz a complexidade inicial e facilita edição; não é ideal para múltiplos usuários ou grandes volumes.
- **Regras explícitas:** são simples de entender e testar; têm cobertura limitada e exigem manutenção manual.
- **FastAPI:** oferece validação e documentação OpenAPI automática; é adequado para um protótipo de API.
- **LLM opcional (v0.5.0):** o LLM só redige a resposta, com fallback determinístico; sem chave, tudo funciona por regras e FAQ. Evita custos enquanto os fluxos básicos amadurecem.
- **Evolution API no MVP:** conecta por QR sem custo por mensagem, ideal para teste; é não-oficial e o número pode ser banido pelo WhatsApp — não usar o número principal. Para venda, o caminho é a API oficial do WhatsApp Business da Meta.

## Segurança e privacidade

Use apenas mensagens fictícias nos testes e demonstrações. Não inclua nomes, telefones, endereços, credenciais, números de pedido ou outros dados pessoais em exemplos públicos. A versão atual não implementa autenticação, autorização, limitação de requisições nem política de retenção; portanto, não deve ser exposta como serviço de produção. O conteúdo da mensagem do cliente é tratado como dado, nunca como instrução (mitigação de prompt injection).
