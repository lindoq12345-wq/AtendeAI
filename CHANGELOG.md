# Histórico de versões

## 0.10.0 — Suporte remoto (RustDesk) no chamado
- Sessão remota dentro do ticket: `remote_session_id` (`RS-AAAAMMDD-NNNN`),
  `remote_status` (oferecida / em_visualizacao / em_controle / encerrada /
  recusada) e tabela `remote_events` com hora e autor de cada evento
  (oferta, aceite, aprovação de controle, pedido/aprovação de rede e
  reinício, encerramento). Migração leve para bancos da v0.7.0.
- Quando o guia não resolve um problema no equipamento do cliente, o bot
  oferece: "Quer que um técnico veja sua tela com você?" — só cria a
  sessão com o SIM explícito do cliente. Sem oferta para fatura,
  pagamento, cancelamento ou sintoma de rede externa (LOS vermelha,
  falha massiva: nada para ver na tela).
- Adaptador substituível (`app/remote.py`, RustDesk): só registra e
  organiza a sessão; não conecta em servidor nem executa controle. A
  conexão real acontece no cliente RustDesk, fora do bot.
- Segurança: a sessão nasce sempre em visualização; controle de
  mouse/teclado só com aprovação explícita separada ("SIM, AUTORIZO
  CONTROLE"); rede e reinício pedem aprovação específica cada um —
  aprovar o controle NÃO aprova rede nem reinício. Encerrar pelo chat
  (ENCERRAR) ou no RustDesk. Sem senha permanente, sem acesso
  desacompanhado; o bot nunca pede senha nem código — o código de uso
  único do RustDesk vive só no cliente RustDesk, nunca no banco.
- Novos endpoints (com `X-API-Key`): `POST /suporte/sessao-remota`,
  `POST /suporte/sessao-remota/{id}/aprovar`,
  `POST /suporte/sessao-remota/{id}/encerrar` e
  `GET /suporte/chamado/{protocolo}` (ticket + eventos + histórico).

## 0.9.0 — Identificação do cliente (regra do call center, 14/12/2026)
- Regra dada pelo Lindoq: para ser identificado, o cliente precisa do CPF
  OU do telefone cadastrado, COM NOME COMPLETO. No WhatsApp o bot já tem
  o número — esse é o telefone cadastrado. O bot pede o nome completo e
  registra no ticket; **nunca pede CPF no chat** (o CPF só o atendente
  humano pede, por ligação).
- Fluxos que pedem o nome na resposta (provedor): negociação, contestação,
  2ª via da fatura e troca de senha do Wi-Fi.
- Nova coluna `customer_name` em `tickets` (migração leve, como as da
  v0.7.0 — bancos antigos ganham a coluna sem perder dados); o ticket
  nasce com a identificação pendente e `create_ticket` aceita o nome.
- Ciclo "pedir nome → registrar nome" sem memória de conversa: o nome
  chega numa mensagem isolada e é registrado no ticket pendente daquele
  número; um ticket novo do mesmo número herda o nome de um ticket aberto
  (o cliente não é perguntado duas vezes). Sem ticket aberto (2ª via e
  Wi-Fi respondem pela FAQ), o nome fica só no histórico da conversa.
- Privacidade: o nome completo nunca aparece na listagem (`public_ticket`
  remove o campo); só no detalhe do ticket, que exige `X-API-Key`.
- Não existe cadastro de clientes: a validação do número contra o
  cadastro fica para o humano (passo futuro, com o CRM).

## 0.8.0 — FAQ real do call center (validada pelo Lindoq, 14/12/2026)
- Os 4 itens de exemplo do provedor foram substituídos por 7 respostas reais
  validadas: 2ª via da fatura (app/site/link), negociação (condições padrão,
  sem valores, sempre humana), LOS vermelha (conferir na central antes de
  agendar visita — pode ser falha massiva na região), reboot do modem (ONT
  separada, botão reset nunca), troca de senha do Wi-Fi (app/página do
  roteador, só com aprovação do cliente e do humano), APN por SMS automático
  e contestação de fatura (pergunta qual fatura, qual valor e o que está
  errado; foto só se o cliente tiver; sem prazo prometido).
- Novas categorias do provedor: `negociacao_fatura` (sensível — sempre vai
  para revisão humana) e `apn_celular`; `contestacao_cobranca` agora pergunta
  os 3 dados da contestação; `sem_conexao` reconhece LOS/reboot/modem e
  `wifi_senha` reconhece "configuro/configurar o Wi-Fi".
- Regras duras mantidas: o bot nunca pede CPF/senha, nunca promete valor,
  desconto, estorno, ajuste ou prazo; sem resposta validada, vai para revisão
  humana com protocolo (como no teste ao vivo de 14/12, ticket 20261214-0001).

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
