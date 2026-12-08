# Histórico de versões

## Em desenvolvimento — Triagem em português brasileiro

- Normaliza acentos e pontuação, reconhece expressões brasileiras e evita coincidências dentro de outras palavras.
- Prioriza pagamento e cancelamento em mensagens com mais de uma intenção, preservando a revisão humana.
- Avaliação original: de 16/20 para 20/20 classificações corretas, com 20/20 decisões de revisão corretas e zero falhas de revisão de casos sensíveis. Novos testes cobrem linguagem cotidiana e casos mistos.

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
