# Histórico de versões

## 0.7.0 — Persistência e fila de transbordo (SQLite)
- Tickets de transbordo persistidos em SQLite (`data/atendeai.db`, zero custo):
  protocolo sequencial por dia que sobrevive a reinícios e nunca repete.
- Histórico de mensagens por número (entrada do cliente e resposta enviada).
- Novos endpoints: `GET /handover` (fila, com filtro `?status=` e paginação)
  e `GET /handover/{protocolo}` (ticket + histórico do cliente).
- Fila protegida por chave de admin (`X-API-Key`, em `ATENDEAI_ADMIN_API_KEY`):
  sem chave, responde 401. Na listagem o número vem mascarado
  (`55629****1234`); o completo só aparece no detalhe do ticket.
- `client_id` desde o dia 1 (um por implantação): a fila de um cliente
  nunca mistura os dados de outro.
- Idempotência por id da mensagem da Evolution: webhook duplicado não
  cria ticket duplicado nem queima número de protocolo.
- Mídia sem texto gera ticket na categoria `midia`, com motivo; o motivo
  da revisão (`review_reason`) vem do orquestrador, nunca inventado.
- Transições de status validadas (não volta para trás) e falha do banco
  não cala o atendimento (responde sem protocolo inventado).
- Protocolo: mantém o formato `AAAAMMDD-NNNN` (o que o cliente já recebe
  por WhatsApp); a garantia de nunca repetir é transacional, igual à de
  um sequencial global — divergência documentada em `app/handover.py`.
- Próximo passo: trocar esta camada por Postgres na hospedagem, sem mudar a API.

## 0.6.0 — Fase 0: recepção por segmento
- Boas-vindas com escopo, limites e aviso anti-golpe na primeira conversa do dia.
- Transbordo humano com expectativa de fila e número de protocolo; fora de horário avisa o retorno.
- Mídia sem texto (foto/documento/áudio) recebe confirmação com protocolo em vez de silêncio.
- Configuração por cliente em `config/cliente.json` (nome, segmento, horários, textos).
- Segmentos com regras próprias: clínica, laboratório, provedor, comércio e imobiliária
  (categorias, sensíveis, textos e FAQ de exemplo por segmento).

## 0.3.0 — Atendimento inicial combinado

- Adicionado `POST /assist` para combinar triagem por palavras-chave e consulta à FAQ.
- Incluídas respostas demonstrativas para pedido incorreto, pagamento e cancelamento.
- Adicionada indicação de revisão humana para pagamentos, cancelamentos e casos sem FAQ adequada.
- Ampliados os testes automatizados e atualizada a documentação.

## 0.2.0 — FAQ inicial

- Adicionado endpoint `GET /faq` para busca lexical na base local em JSON.
- Adicionadas normalização de texto, documentação e testes da FAQ.

## 0.1.0 — Estrutura inicial

- Criada API FastAPI com verificação de saúde e classificação básica por regras.

## 0.4.0
- Fluxo multiagente (customer, research, executor, supervisor) e endpoint POST /orchestrate.
- Research agent usa a consulta por categoria, como o /assist.
- Ações sensíveis (pagamento, cancelamento) continuam bloqueadas e vão para revisão humana.

## 0.5.0
- Resposta ao cliente via LLM (Gemini ou Anthropic) com fallback para FAQ/regras; campo reply_source.
- response_model no /orchestrate.
- Executor e supervisor seguem determinísticos; o LLM nunca decide ações.

## 0.5.1
- Avaliação offline (evals/): 20 casos, métricas de triagem e segurança, relatório em docs/EVAL.md.
