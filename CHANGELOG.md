# Histórico de versões

## Não lançado — adaptador oficial da Meta Cloud API
- Adaptador Meta (`app/meta.py`, novo): com `WHATSAPP_PROVIDER=meta`, o
  webhook (`POST /webhooks/whatsapp`) e o envio passam a usar a API
  oficial do WhatsApp Business da Meta — verificação GET com
  `hub.challenge`, autenticação POST com `X-Hub-Signature-256`
  (HMAC-SHA256 com o App Secret), recebimento no formato oficial da
  Meta e envio pela Graph API v27.0. O padrão continua sendo a
  Evolution (`WHATSAPP_PROVIDER` ausente ou `evolution`): nada muda
  para quem já usa a Evolution. Variáveis novas (`.env.example`):
  `META_ACCESS_TOKEN`, `META_PHONE_NUMBER_ID`, `META_WABA_ID`,
  `META_VERIFY_TOKEN`, `META_APP_SECRET` e `META_GRAPH_API_VERSION`.
  Sem App Secret, o webhook Meta responde 503; sem assinatura, 401;
  assinatura inválida ou corpo alterado, 403 — as mesmas regras do
  webhook Evolution (plano de testes §1, S1/S2/S9/S10).
- O processamento é o mesmo nos dois provedores: orquestrador, guia,
  identificação, transbordo humano, protocolos, deduplicação pelo ID
  original da mensagem (wamid) e fila de reenvio persistente (E7).
  Privacidade (S7/S8) preservada: o bot nunca pede CPF no chat e os
  logs do adaptador registram só o número mascarado e o ID da mensagem.
- Testes novos (`tests/test_meta_adapter.py`, 17): verificação do
  webhook, recusas 401/403/503, corpo alterado, recebimento e resposta,
  duplicata do mesmo wamid, recibos de entrega ignorados, mídia sem
  texto, isolamento entre provedores e chamada à Graph API (mockada).
  Suíte completa: 281 passed (264 anteriores + 17 novos), 1 warning
  conhecido (Starlette/httpx).
- Documentação: seção Meta em `docs/WHATSAPP_MVP.md` (criação do app,
  tokens, cadastro do webhook, validação). Limitação conhecida: no
  plano gratuito do Render o SQLite é efêmero — a persistência segue
  pendente e a URL no ar sozinha não homologa o G-V1. Falta, fora
  deste PR: criar o app Meta + tokens, validar o webhook e rodar as 4
  conversas do G-V6 (PIL1–PIL4).
- Instrumentação do erro de envio Meta (`app/meta.py`, `app/outbox.py`):
  `send_meta_message` passa a registrar no log o status HTTP e o corpo
  de erro da Meta (`code`, `message`, `error_subcode`, `fbtrace_id`) e
  o outbox guarda o status em `error_type` (`HTTPStatusError:401`,
  `HTTPStatusError:403`) — antes o log era cego e não dava para
  distinguir 401 (token) de 403 (app/permissão). O raise continua: o
  retry (E7) não muda. Testes novos: 2 em `tests/test_meta_adapter.py`
  (401/403) e 2 em `tests/test_outbox.py` (401/403). Suíte completa:
  285 passed (281 anteriores + 4 novos), 1 warning conhecido.
- Teto de reenvio do outbox (`app/outbox.py`, `app/handover.py`): uma
  recusa permanente (HTTP 4xx — 400/131030, 401/190, 403/10) é
  descartada após 3 tentativas; um erro transitório (5xx, queda de
  conexão, timeout, sem confirmação) continua com o backoff de sempre
  até 10 tentativas e depois também é descartado. Antes, uma recusa
  400 ficava sendo reenviada a cada minuto para sempre — e, quando o
  bloqueio saísse, as respostas velhas chegariam todas de uma vez. A
  linha descartada é estacionada (`due_at=None`, nunca mais pega pelo
  `claim`) e marcada com `failed_at` (coluna nova, via migração leve
  em bancos antigos). Não muda: sucesso, deduplicação pelo wamid,
  backoff transitório, tokens, segredos e variáveis de ambiente.
  Testes novos: 3 em `tests/test_outbox.py` (400/131030 descartado
  após 3 tentativas; 500 e ConnectionError com backoff até 10 e
  depois descartados). Suíte completa: 288 passed (285 anteriores +
  3 novos), 1 warning conhecido.
- Normalização do celular brasileiro no envio Meta (`app/meta.py`):
  o webhook entrega o remetente como wa_id SEM o 9 (556281036811) e
  a lista de permitidos do número de teste compara o destinatário de
  forma exata com o número cadastrado COM o 9 (5562981036811) — o
  envio sem o 9 era recusado sempre com 131030 ("Recipient phone
  number not in allowed list"), confirmado por teste direto na Graph
  API (com o 9 aceito, sem o 9 recusado, mesmo token). Agora
  `send_meta_message` recoloca o 9 quando o número tem 12 dígitos
  começando com 55 e o dígito após o DDD é 6, 7, 8 ou 9 (faixa de
  celular; fixo começa com 2–5). Números com 13 dígitos (já com o
  9), fixos e números de outros países não mudam; o log continua
  mascarando o número. Não muda: dedup pelo wamid, webhook, outbox,
  tokens e variáveis de ambiente. Testes novos: 6 em
  `tests/test_meta_adapter.py` (5 casos do normalizador + envio sem
  o 9 sai com o 9 na Graph API mockada). Suíte completa: 294 passed
  (288 anteriores + 6 novos), 1 warning conhecido.
- Instrumentação do log do webhook Meta (`app/main.py`, `app/meta.py`,
  `app/whatsapp.py`): o log de sucesso era invisível no Render — as
  linhas "Resposta enviada" e "Envio confirmado" são `logger.info` e
  o uvicorn não configura o logger root, então INFO era descartado e
  só WARNING/ERROR apareciam; por isso as recusas apareciam e o
  sucesso nunca, e o silêncio do log parecia falha. Agora
  `logging.basicConfig(level=logging.INFO)` no import do app faz o
  INFO aparecer. Além disso, o webhook passa a registrar o que antes
  sumia em silêncio com 200 OK: quantidade de mensagens e de eventos
  de status recebidos (novo `extract_meta_statuses` em `app/meta.py`,
  com `status` + `code`/`message` do erro quando há — ex.: 130497,
  bloqueio de país), wamid agendado ou duplicado, início do
  processamento em BackgroundTasks (wamid + número mascarado, nunca
  o texto nem o número completo) e o `reply_id` com o retorno do
  `send_one` em `_queue_and_send`. Só logs — nenhum comportamento
  muda. Testes novos: 5 em `tests/test_meta_adapter.py` (extração de
  status com erro; contagem + status de falha; só status de falha
  sem agendar; duplicata; processamento e reply_id com caplog).
  Suíte completa: 299 passed (294 anteriores + 5 novos), 1 warning
  conhecido.

## 0.11.0 — Diagnóstico estruturado + painel do técnico
- Endpoints próprios do painel (decisão do Lindoq, 14/12): a página do
  painel passa a chamar SÓ `/painel/api/*` — `GET /painel/api/fila`
  (mesma lista de `GET /handover`), `GET /painel/api/ticket/{protocolo}`
  (mesmo chamado completo de `GET /suporte/chamado/{protocolo}`),
  `POST /painel/api/ticket/{protocolo}/sessao-remota`,
  `POST /painel/api/sessao-remota/{id}/aprovar` e
  `POST /painel/api/sessao-remota/{id}/encerrar` — todos com
  `require_painel_auth`, então o painel inteiro funciona com a senha
  do painel, sem a chave de admin. A lógica é compartilhada com a API
  geral (mesma resposta, mesma validação 404/409); a diferença é só a
  autenticação. A senha do painel continua NÃO abrindo a API geral
  (`GET /handover`, `GET /handover/{protocolo}`, `/suporte/*`,
  `GET /resumo-dia`). Custo: R$ 0 — os endpoints são código dentro do
  próprio bot (mesmo app, mesmo servidor); nada de serviço externo,
  hospedagem nova ou gasto novo.
- Guia no WhatsApp (decisão do Lindoq, 14/12): o guia passa a ser
  acionado também no webhook (`compose_reply`) quando o segmento do
  cliente é `suporte_tecnico` — a triagem caindo numa das 5 categorias
  do guia abre o diálogo, e uma sessão em andamento continua por ali
  (sem re-perguntar). Os endpoints `POST /suporte/iniciar` e
  `POST /suporte/responder` continuam funcionando como estão. A FAQ
  real, a identificação e a sessão remota não mudam de comportamento.
- Senha separada do painel (decisão do Lindoq, 14/12): `GET /painel`
  (e os endpoints próprios `/painel/api/*`) aceita, além da chave de
  admin, uma senha própria da variável `ATENDEAI_PAINEL_SENHA`
  (configurar no `.env`, valor diferente da chave; sem ela, só a chave
  de admin abre o painel). A senha do painel abre SÓ o painel: não
  abre `GET /handover`, `GET /handover/{protocolo}`, `/suporte/*` nem
  `GET /resumo-dia`. A página do painel chama SÓ os endpoints próprios
  `/painel/api/*` (fila, detalhe, assumir, resolver e sessão remota),
  então lista e detalhe carregam com a senha separada.
- Diagnóstico estruturado (`app/diagnostico.py`, novo): o guia identifica
  equipamento e sintoma, faz no máximo 3 perguntas curtas (uma de cada
  vez, só as que mudam o próximo passo), orienta verificações seguras do
  mais simples ao mais invasivo e registra tudo no chamado. O diálogo tem
  memória: a 2ª mensagem não repete a pergunta 1. Se resolve, fecha o
  chamado como resolvido pelo guia, com o passo que resolveu; se não
  resolve, encaminha ao técnico com o diagnóstico organizado. Regras
  determinísticas (não LLM). Os 3 fluxos do MVP (impressora offline,
  Wi-Fi sem internet, webcam não reconhecida) e os 5 grupos da seção 2.2
  (computador, celular, impressora/scanner, rede, periféricos) têm
  roteiro; fora do MVP (servidor, AD, recuperação de dados, vírus,
  troca de peça) vai direto ao técnico, sem promessa.
- Chamado estendido: campos novos no ticket (`equipamento`, `modelo`,
  `sintoma`, `perguntas_respostas`, `verificacoes_tentadas`,
  `diagnostico`, `acoes_remotas`, `suporte_status` — aberto /
  aguardando_tecnico / em_atendimento / resolvido / encerrado — mais
  `resolucao` e `passo_resolucao`), com migração leve para bancos da
  v0.10.0. `GET /handover` inclui os chamados de suporte com equipamento
  e diagnóstico; `acoes_remotas` espelha os eventos da sessão remota.
- Novos endpoints: `POST /suporte/iniciar`, `POST /suporte/responder`
  (diálogo do guia) e `GET /resumo-dia` (lado pessoal, autenticado).
  `GET /suporte/chamado/{protocolo}` agora devolve o diagnóstico
  estruturado junto. Novo segmento `suporte_tecnico` na triagem.
- Painel do técnico (`GET /painel`, `app/painel.html`): página servida
  pelo próprio app, sem dependência nova e sem hospedagem nova. O
  dashboard vem primeiro, antes da lista: abertos/aguardando técnico,
  resolvidos pelo guia (hoje), sessões remotas ativas e total do dia,
  em números grandes, legíveis no celular de relance — depois os casos
  mais urgentes e a fila. Regra de urgência (documentada em
  `app/main.py`): categoria sensível primeiro, mais antigo primeiro.
  Detalhe do ticket com mensagens, diagnóstico e eventos da sessão;
  ações: assumir, resolver, criar sessão, aprovar controle, encerrar.
- Autenticação do painel: HTTP Basic Auth com a chave de admin como
  senha (o navegador pede, guarda e reenvia sozinho; a chave nunca
  aparece no HTML/JS). A API aceita `X-API-Key` ou Basic com a mesma
  chave — nada muda para quem já usa a chave no cabeçalho.
- Notificação: o painel atualiza sozinho a cada 15s (polling) e mostra
  alerta visual e sonoro quando chega um chamado novo ou uma sessão
  remota é aceita (o som precisa de um toque no botão "Som", por regra
  do navegador). Decisão documentada: sem push de WhatsApp (só com a
  API oficial da Meta/CNPJ, passo futuro) e sem e-mail — o painel é o
  canal de notificação.
- Segurança mantida: o guia nunca pede CPF/senha, nunca promete valor,
  desconto ou prazo e nunca orienta abrir o equipamento, mexer em
  fiação interna, baixar programa ou digitar senha — conferido por
  testes em todos os fluxos.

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
