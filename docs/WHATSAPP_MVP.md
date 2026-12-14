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
- Um número de WhatsApp só para o teste, com o celular por perto para ler o QR code.
- Um segundo celular (ou pedir a alguém) para mandar as mensagens de teste.
- (Opcional) Chave do Google AI Studio (`GEMINI_API_KEY`) para respostas via LLM.
  Sem ela, o atendimento funciona por regras/FAQ — o teste vale do mesmo jeito.

## Passo a passo

### 1. Subir a pilha

```bash
git clone https://github.com/lindoq12345-wq/AtendeAI.git
cd AtendeAI
git checkout feat/whatsapp-evolution-mvp   # depois do merge, use a main
cp .env.example .env
# Edite o .env: troque EVOLUTION_API_KEY e POSTGRES_PASSWORD por valores fortes.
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

### 3. Apontar o webhook para o AtendeAI

No Manager, na instância `atendeai`, configure o webhook:

- URL: `http://atendeai-api:8000/webhooks/whatsapp`
  (os dois serviços estão na mesma rede Docker; se a Evolution estiver em
  outra máquina, use a URL pública da API do AtendeAI)
- Eventos: ative pelo menos `MESSAGES_UPSERT`.

Alternativa por API:

```bash
curl -X POST http://localhost:8080/webhook/set/atendeai \
  -H "apikey: SUA_CHAVE" -H "Content-Type: application/json" \
  -d '{"webhook": {"enabled": true, "url": "http://atendeai-api:8000/webhooks/whatsapp", "events": ["MESSAGES_UPSERT"]}}'
```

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
de fila e número de protocolo, fora do horário da equipe a resposta avisa o
horário de retorno, e foto/documento/áudio sem texto recebe confirmação com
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
