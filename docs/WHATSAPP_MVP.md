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
- **Persistência e fila de transbordo humano:** hoje `human_review_required`
  é só uma flag no JSON e no log — não há ticket, notificação nem histórico
  por número.
- **FAQ real da empresa** no lugar do `data/faq.json` de demonstração.
- **API oficial da Meta** no lugar da Evolution antes de atender clientes
  de verdade (sem risco de banimento do número).
