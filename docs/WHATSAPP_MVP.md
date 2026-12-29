# WhatsApp MVP — teste ao vivo (Evolution API)

Objetivo: provar que o AtendeAI atende de verdade numa conversa de WhatsApp,
antes de qualquer venda. O motor já foi provado sem telefone
(`scripts/simulate_whatsapp.py`); aqui vai o teste com número real.

> **Aviso importante:** a Evolution API é não-oficial (usa o WhatsApp Web por
> baixo). O WhatsApp pode banir o número conectado. Use um número de TESTE
> (chip secundário ou um número só para isso), **nunca o seu número principal
> nem o de um cliente**. Para vender, o caminho é a API oficial do WhatsApp
> Business da Meta.

## O que você precisa

- Um computador com Docker e Docker Compose (PC com Docker Desktop, ou uma VPS Linux).
- O assinador privado `evolution-signer`, incluído no Compose. Configure o webhook por instância na seção 3.
- Um número de WhatsApp só para o teste, com o celular por perto para ler o QR code.
- Um segundo celular (ou pedir a alguém) para mandar as mensagens de teste.
- (Opcional) Chave do Google AI Studio (`GEMINI_API_KEY`) para respostas via LLM.
  Sem ela, o atendimento funciona por regras/FAQ — o teste vale do mesmo jeito.

## Passo a passo

### 1. Subir a pilha

```bash
git clone https://github.com/lindoq12345-wq/AtendeAI.git
cd AtendeAI
# Use a revisão com a validação de assinatura do webhook.
cp .env.example .env
# Preencha EVOLUTION_API_KEY, POSTGRES_PASSWORD, EVOLUTION_WEBHOOK_TOKEN
# e ATENDEAI_WEBHOOK_SECRET com valores fortes e distintos.
docker compose config --quiet
docker compose up -d --build
docker compose ps   # confira os cinco serviços
```

Confira a API:

```bash
curl http://localhost:8000/
curl http://localhost:8000/webhooks/whatsapp
# Esperado: {"status":"ok","instance":"atendeai","provider":"evolution"}
```

### 2. Criar a instância e ler o QR code (só você faz isso)

1. Abra o Evolution Manager: http://localhost:8080/manager
   (login com a `EVOLUTION_API_KEY` do `.env`, se pedir).
2. Crie uma instância com o nome `atendeai`.
3. Clique em **Connect** e escaneie o QR code com o WhatsApp do número de teste
   (WhatsApp > Aparelhos conectados > Conectar um aparelho).
4. Aguarde o status ficar conectado/`open`.

### 3. Entregar eventos assinados ao AtendeAI

A [Evolution API 2.3.8](https://github.com/EvolutionAPI/evolution-api/blob/2.3.8/src/api/integrations/event/webhook/webhook.controller.ts)
aceita cabeçalhos configurados e permite gerar um JWT. Esse código não
calcula a assinatura do corpo exigida pelo AtendeAI. Uma conexão direta
do Manager à rota será recusada. Um valor fixo no cabeçalho também falha.

O serviço `evolution-signer` executa `app.evolution_signer:app` na rede
interna `eventos`, sem porta publicada. O Compose expõe o Manager e a API
somente no host local (127.0.0.1). Mantenha a porta do assinador privada.

1. Gere dois valores independentes de alta entropia (por exemplo, 32 bytes
   aleatórios em hexadecimal para cada um). O Compose fornece
   `ATENDEAI_WEBHOOK_SECRET` apenas ao assinador e ao receptor. Nunca
   cadastre esse segredo na Evolution. O assinador usa `EVOLUTION_WEBHOOK_TOKEN`
   para autenticar a origem. Guarde as chaves fora do Git.
2. Configure o webhook **da instância** que tem o nome de `EVOLUTION_INSTANCE`.
   Selecione somente `MESSAGES_UPSERT`. No campo de cabeçalhos, substitua
   o marcador abaixo pelo valor de `EVOLUTION_WEBHOOK_TOKEN` sem aspas
   extras. O cadastro é uma etapa manual. O Compose não altera a instância.

```json
{
  "webhook": {
    "enabled": true,
    "url": "http://evolution-signer:8001/events/evolution",
    "byEvents": false,
    "base64": false,
    "events": ["MESSAGES_UPSERT"],
    "headers": {"Authorization": "Bearer <TOKEN_DE_ORIGEM>"}
  }
}
```

3. O assinador exige um único cabeçalho de autorização, JSON sem
   compressão de até 1 MiB, evento `messages.upsert`, instância exata,
   `data.message` e `data.key.id` preenchido. Origem ausente ou ambígua
   recebe 401. Token ou instância incorretos recebem 403. Configuração
   ausente, em branco ou com token igual ao segredo HMAC recebe 503.
4. A entrega segue para `http://atendeai-api:8000/webhooks/whatsapp`
   (o padrão; configurável com `ATENDEAI_WEBHOOK_URL` no ambiente do
   assinador quando a API está fora da rede do Compose).
   O assinador envia os bytes originais, sem reserializar o JSON, com
   `Content-Type: application/json` e um único `X-Hub-Signature-256`
   no formato `sha256=<hexadecimal minúsculo>`. O cálculo é HMAC-SHA256
   com a chave em UTF-8. Nenhum cabeçalho da origem é copiado.
   O assinador devolve o status do receptor sem o conteúdo. Falhas de
   transporte e redirecionamentos resultam em 502. A deduplicação por
   ID continua a cargo do AtendeAI.

Para conferir o S4 sem disparar atendimento, o POST anônimo de um JSON
vazio deve ser recusado mesmo antes da validação do evento. No host,
rode o primeiro comando. O segundo usa a rede interna do Compose.

```bash
curl -i -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8000/webhooks/whatsapp
docker compose exec -T atendeai-api python -c "import httpx; print(httpx.post('http://evolution-signer:8001/events/evolution', json={}).status_code)"
```

Espere 401 em ambos quando configurados. Um 503 também bloqueia o acesso,
mas exige revisar a configuração antes do piloto. Evite registrar cabeçalhos,
corpos, variáveis de ambiente ou saídas completas de `docker compose config`.
Não habilite o log `WEBHOOKS` da Evolution. O corpo pode conter `apikey`.

#### Respostas do receptor AtendeAI

| Resultado do POST | Significado |
|---|---|
| 401 ou 403 | Assinatura ausente, ambígua ou inválida |
| 503 | Segredo ausente ou em branco, ou falha na reserva no banco |
| 400 | Mensagem processável sem identificador válido |
| 200 com `received` | Evento reservado para processamento em segundo plano |
| 200 com `ignored` e `duplicate` | ID já reservado para o cliente, sem nova tarefa |

O GET indica que a rota está no ar. Para validar a entrada, teste o POST.
O HTTP 200 da entrada confirma o recebimento do evento. A confirmação do
envio da resposta é registrada separadamente.

#### Recuperação automática de respostas

Execute a API com o ciclo de vida ASGI habilitado e mantenha o mesmo banco
SQLite em `ATENDEAI_DB_PATH`, o mesmo cliente e a mesma `EVOLUTION_INSTANCE`
após reiniciar. O processo retoma a fila sozinho, mesmo sem novos webhooks.
Uma réplica que usa outro arquivo SQLite não compartilha as reservas.

O AtendeAI grava o par de mensagens e a pendência na mesma transação.
A resposta à mídia sem legenda é o texto de confirmação com o protocolo.
O monitor reutiliza a saída de `messages`, sem recriar o ticket ou avançar
o diagnóstico. A chave de envio é o par cliente e ID da mensagem recebida.
Uma reentrega do webhook continua retornando `ignored/duplicate`.

- `whatsapp_outbox` guarda uma linha por resposta. Os estados são `pending`,
  `sending` e `sent`. A baixa mantém o registro com `sent_at` preenchido e
  `due_at` nulo. As datas da fila são segundos Unix.
- `whatsapp_attempts` registra início, fim, resultado e tipo de erro de cada
  tentativa. O conector precisa confirmar o envio. Exceção ou falta de
  confirmação agenda uma nova tentativa após 1, 2, 4, 8, 16, 32 e depois
  60 segundos, repetindo esse último intervalo enquanto a falha persistir.
- A cada meio segundo de ociosidade, o monitor verifica se há trabalho.
  A reserva de uma tentativa dura 90 segundos. Se o processo cair durante
  o envio, outro processo pode retomá-lo após esse prazo. A tentativa
  interrompida fica registrada como `interrupted`.

Para conferir a fila local sem exibir o número ou o texto do cliente, use
a consulta abaixo no SQLite da implantação.

```sql
SELECT q.reply_id, q.state, q.attempts, q.due_at, q.sent_at,
       a.attempt, a.outcome, a.error_type
FROM whatsapp_outbox q
LEFT JOIN whatsapp_attempts a ON a.reply_id = q.reply_id
ORDER BY q.reply_id DESC, a.attempt DESC
LIMIT 50;
```

O controle local evita duas tentativas simultâneas durante a reserva.
Se o conector aceitar a mensagem e a confirmação se perder antes da baixa,
o reenvio pode duplicar a entrega externa. Para cobrir essa janela, o
conector também precisa reconhecer a mesma chave de envio ou permitir
consultar o resultado. A fila começa quando a resposta é gravada. Uma
queda durante a composição anterior à gravação fica fora dessa recuperação.
Na atualização de um banco antigo, o histórico anterior não é reenviado
porque não há comprovação de quais saídas falharam.

### 4. Mandar as mensagens de teste

Do segundo celular, mande para o número de teste:

1. `Meu pedido está atrasado e ainda não chegou`
   Esperado: a resposta da FAQ sobre acompanhar o pedido, em poucos segundos.
2. `Meu pedido atrasou e quero cancelar`
   Esperado: resposta de cancelamento avisando que vai para análise humana.
3. `Meu pedido veio errado`
   Esperado: resposta orientando a registrar o problema no suporte do pedido.

Acompanhe os logs:

```bash
docker compose logs -f atendeai-api
# Mostra as mensagens recebidas e os envios; mensagens que exigem revisão
# humana aparecem marcadas no log.
```

### 5. Critério de aprovação

O teste passa se as 3 mensagens receberem resposta no WhatsApp em até ~10
segundos cada, com o conteúdo certo. Se alguma não responder, anote a mensagem
exata enviada, a hora e o que aparece no log — e não venda ainda.

## O que ainda falta para produção 24h (não é este MVP)

- **Hospedagem 24h:** uma VPS com Docker (estimativa: ~R$ 30–50/mês num plano
  básico) ou PaaS (Render/Railway/Fly.io). Hoje a pilha só roda enquanto o
  computador estiver ligado.
- **HTTPS** com certificado válido para os acessos externos. No Compose
  de teste o tráfego interno usa HTTP. Se separar os serviços entre hosts,
  use rede privada e TLS com verificação de certificado, ajuste o destino
  interno do assinador e repita a recusa anônima em cada ambiente.
- **Persistência e fila de transbordo humano (resolvido na v0.7.0):**
  tickets em SQLite (`data/atendeai.db`, `ATENDEAI_DB_PATH` para mudar o
  caminho), protocolo sequencial que sobrevive a reinícios, histórico por
  número e endpoints `GET /handover` e `GET /handover/{protocolo}` — ambos
  com chave de admin (`X-API-Key`, `ATENDEAI_ADMIN_API_KEY`; sem ela, 401),
  número mascarado na listagem, `client_id` por implantação e idempotência
  por id da mensagem. Falta só a notificação à equipe quando um ticket novo
  chega (hoje a equipe precisa consultar a fila).
- **FAQ real da empresa** no lugar do `data/faq.json` de demonstração.
- **API oficial da Meta** no lugar da Evolution antes de atender clientes
  de verdade (sem risco de banimento do número).

## Fase 0 — recepção por segmento (v0.6.0)

O robô se apresenta na primeira conversa do dia (boas-vindas, escopo,
limites e aviso anti-golpe), o transbordo humano responde com expectativa
de fila e número de protocolo. Fora do expediente, a FAQ do provedor e do
suporte técnico traz somente a orientação cadastrada quando dispensa revisão
humana. Sem protocolo, o rodapé de horário usa a versão neutra do segmento.
Foto, documento ou áudio sem texto recebe confirmação com
protocolo em vez de silêncio. A primeira conversa do dia vive em memória;
desde a v0.7.0 o sequencial de protocolo, os tickets e o histórico vivem
em SQLite e sobrevivem a reinícios.

### Configurar um cliente novo (sem editar código)

Edite `config/cliente.json` (modelo em `config/cliente.exemplo.json`):

```json
{
  "business_name": "Clínica Exemplo",
  "segment": "clinica",
  "welcome_enabled": true,
  "business_hours": {
    "days": [0, 1, 2, 3, 4],
    "start": "08:00",
    "end": "18:00",
    "label": "de segunda a sexta, das 8h às 18h"
  },
  "texts": {}
}
```

- `segment`: `clinica`, `laboratorio`, `provedor`, `comercio` ou
  `imobiliaria`. Cada segmento tem categorias, assuntos sensíveis (que vão
  para humano), textos e FAQ próprios — clínica não segue a regra da
  imobiliária. Na imobiliária, por exemplo, proposta/negociação e cobrança
  de aluguel sempre vão para corretor/equipe, e o anti-golpe é sobre boleto
  falso; na clínica, sintoma/urgência e resultado de exame vão para a equipe.
- `business_hours.days`: segunda=0 ... domingo=6; `label` é o texto que o
  cliente lê na mensagem de fora de horário e no transbordo.
- `texts`: textos próprios opcionais (`welcome`, `handoff`, `off_hours`,
  `media_ack`) com os campos `{business_name}`, `{hours_label}`,
  `{protocol}` e `{category_label}`. Vazio = texto-modelo do segmento.
- Em Docker, `ATENDEAI_SEGMENT` e `ATENDEAI_BUSINESS_NAME` no `.env` têm
  precedência sobre o arquivo; a pasta `config/` é montada no container.
- A FAQ de cada segmento fica em `data/faq.json` (campo `segment`); os itens
  marcados `"example": true` são fictícios e devem ser substituídos pela
  base real do cliente antes de vender.
- Confira a configuração ativa em `GET /config` e `GET /webhooks/whatsapp`.

## API oficial da Meta (Cloud API) — WHATSAPP_PROVIDER=meta

A Evolution é não-oficial; para o piloto e para vender, o caminho é a
API oficial do WhatsApp Business da Meta (Cloud API). O adaptador
(`app/meta.py`, testes em `tests/test_meta_adapter.py`) usa a mesma
rota do webhook (`POST /webhooks/whatsapp`), o mesmo processamento
(orquestrador, guia, identificação, transbordo humano, protocolos,
deduplicação e fila de reenvio) e a mesma fila de saída — só mudam a
autenticação do webhook, o formato do payload de entrada e o transporte
de envio (Graph API em vez da Evolution). Com `WHATSAPP_PROVIDER`
ausente ou `evolution`, nada muda.

### 1. Criar o aplicativo Meta (grátis, sem cartão)

1. Em [Meta for Developers](https://developers.facebook.com/), crie um
   aplicativo "AtendeAI Universal", caso de uso "Conectar-se com clientes
   pelo WhatsApp" (WhatsApp > Quickstart > API Setup).
2. O painel já traz um número de teste e um token temporário (normalmente
   expira em 24 horas): anote o Access Token, o Test Phone Number, o
   Phone Number ID e o WhatsApp Business Account ID.
3. Gere o Verify Token (valor aleatório, por exemplo
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`) e
   copie o App Secret (Settings > Basic > App Secret). Não cadastre o
   seu número pessoal como número comercial.
4. Não adicione cartão de crédito: a Meta dá conta e número para
   desenvolvimento sem meio de pagamento. As 1.000 primeiras mensagens
   de serviço por mês, por número, são gratuitas — as 4 conversas do
   piloto (G-V6, PIL1–PIL4) cabem no gratuito.

### 2. Configurar o ambiente

No `.env` (ou nas variáveis do Render), preencha:

```bash
WHATSAPP_PROVIDER=meta
META_ACCESS_TOKEN=<token de acesso>
META_PHONE_NUMBER_ID=<phone number id>
META_WABA_ID=<whatsapp business account id>
META_VERIFY_TOKEN=<mesmo valor cadastrado no painel da Meta>
META_APP_SECRET=<app secret>
META_GRAPH_API_VERSION=v27.0
```

Sem `META_APP_SECRET`, o webhook Meta responde 503 (indisponível);
sem assinatura, 401; com assinatura inválida ou corpo alterado, 403
— as mesmas regras do webhook Evolution (plano de testes §1, S1/S2/S9/S10).

### 3. Cadastrar o webhook no painel da Meta

Em WhatsApp > Configuration > Webhook, cadastre a URL pública da API
(`https://<sua-api>/webhooks/whatsapp`, HTTPS) e o mesmo Verify Token
do `.env`, e assine o campo `messages`. A Meta verifica com um GET
(`hub.mode=subscribe`, `hub.verify_token`, `hub.challenge`) — a API
devolve o challenge como texto puro quando o token confere (403 quando
não confere). Confira o status:

```bash
curl https://<sua-api>/webhooks/whatsapp
# Esperado: {"status":"ok","instance":"<phone number id>","provider":"meta", ...}
```

### 4. Validar o recebimento e o envio

Mande as mensagens de teste do número de teste para o número do bot
(as 4 conversas do piloto estão no plano de testes, seção 11) e
acompanhe a fila em `GET /handover` (chave de admin). O envio sai pela
Graph API (`POST https://graph.facebook.com/v27.0/{PHONE_NUMBER_ID}/messages`);
se falhar, a resposta fica na fila persistente e é reenviada
automaticamente (E7), como no envio Evolution.

### Limitação conhecida (não resolvida neste PR)

No plano gratuito do Render, o serviço dorme após 15 minutos sem uso
e o disco local é temporário: o SQLite (tickets, protocolos,
deduplicação e fila de saída) pode ser perdido num reinício, redeploy
ou repouso. Por isso, a URL no ar sozinha não homologa o G-V1 — a
persistência precisa ser resolvida sem custo e validada à parte.
Enquanto isso, o piloto com a Meta vale como teste, não como prova
de hospedagem contínua.
