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
- Um emissor autenticado que assine os eventos conforme a seção 3. O Compose deste repositório não inclui esse serviço. Sem ele, use apenas o simulador local.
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
# Defina EVOLUTION_API_KEY, POSTGRES_PASSWORD e ATENDEAI_WEBHOOK_SECRET com valores fortes e distintos.
docker compose up -d
docker compose ps   # os 4 serviços devem estar "running"/"healthy"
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

Configure o evento `MESSAGES_UPSERT` para um assinador privado que valide a
origem da entrega e a instância antes de assinar. Restrinja sua entrada à
Evolution autorizada. Nunca ofereça assinatura pública de conteúdo arbitrário.
O assinador envia ao `POST /webhooks/whatsapp` o corpo original, incluindo
`data.key.id`, com `Content-Type: application/json` e um único cabeçalho
`X-Hub-Signature-256: sha256=<hexadecimal minúsculo>`. Use HTTPS entre hosts.

O assinador calcula o valor sobre os mesmos bytes que serão enviados. O
simulador em `scripts/simulate_whatsapp.py` contém um exemplo completo.

```python
signature = "sha256=" + hmac.digest(secret.encode("utf-8"), body, "sha256").hex()
```

| Resultado do POST | Significado |
|---|---|
| 401 ou 403 | Assinatura ausente, ambígua ou inválida |
| 503 | Segredo ausente ou em branco, ou falha na reserva no banco |
| 400 | Mensagem processável sem identificador válido |
| 200 com `received` | Evento reservado para processamento em segundo plano |
| 200 com `ignored` e `duplicate` | ID já reservado para o cliente, sem nova tarefa |

O GET indica que a rota está no ar. Para validar a entrada, teste o POST.
O SQLite precisa persistir e ser compartilhado pelos processos da mesma
implantação. Uma reserva evita repetir efeitos mesmo após reinício, mas
uma queda após a reserva pode interromper o atendimento. Ainda falta uma
fila persistente para recuperar envios interrompidos. O HTTP 200 não
comprova a chegada da resposta ao WhatsApp.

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
- **URL pública com HTTPS** para o webhook, se a Evolution e a API não
  estiverem na mesma máquina (ngrok/Cloudflare Tunnel para teste; domínio
  próprio com Caddy/Nginx para produção).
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
