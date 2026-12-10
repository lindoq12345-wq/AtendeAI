# Roadmap do AtendeAI

O roadmap é uma proposta de evolução. Os itens futuros não devem ser apresentados como funcionalidades concluídas.

## Concluído — versão 0.5.0

- [x] Estrutura inicial em Python e API com FastAPI.
- [x] Endpoint de triagem por regras (categorias sensíveis com precedência).
- [x] Base FAQ em JSON e endpoint de consulta lexical (pergunta real primeiro, consulta da categoria como fallback).
- [x] `POST /assist` combina triagem e FAQ.
- [x] Sinalização de revisão humana para pagamentos, cancelamentos e ausência de resposta adequada.
- [x] Orquestrador multiagente (customer, research, executor, supervisor) com trava de segurança.
- [x] Resposta opcional via LLM (Gemini/Anthropic) com fallback determinístico para FAQ ou regras.
- [x] Avaliação offline com 22 casos (18/22 de acerto de categoria, 22/22 de revisão humana, 0 falhas de segurança).
- [x] Testes automatizados para o fluxo combinado (42 testes).
- [x] Documentação técnica e instruções locais atualizadas.

## Em desenvolvimento — MVP de WhatsApp (branch `feat/whatsapp-evolution-mvp`)

- [x] Webhook `POST /webhooks/whatsapp` com resposta imediata e processamento em `BackgroundTasks`.
- [x] Envio de resposta pela Evolution API (`POST /message/sendText/{instance}`).
- [x] `docker-compose.yml` com Evolution API + Postgres + Redis + API do AtendeAI.
- [x] Simulação de conversa completa sem telefone real (`scripts/simulate_whatsapp.py`).
- [ ] Teste ao vivo com número real (QR lido pelo dono do número) — passos em `docs/WHATSAPP_MVP.md`.
- [ ] Persistência de conversas e fila real de transbordo humano (hoje `human_review_required` é só uma flag).

## Etapas posteriores

### Qualidade e robustez
- [ ] Expandir casos de teste e medir cobertura.
- [ ] Melhorar normalização e classificação de mensagens (gírias, sinônimos, mensagens com dois problemas fora das categorias sensíveis).
- [ ] Adicionar logging sem registrar dados pessoais.
- [ ] Adicionar CI para executar testes em cada atualização.

### Dados e recuperação
- [ ] Avaliar persistência em banco de dados.
- [ ] Organizar FAQ com identificadores, categorias e fontes (FAQ por empresa / multi-tenant).
- [ ] Implementar recuperação semântica e avaliar RAG com citações das fontes recuperadas.

### IA generativa com responsabilidade
- [x] Integração com LLM usando variáveis de ambiente para segredos (v0.5.0).
- [x] Restringir a resposta ao contexto recuperado; fallback, limites e validação (v0.5.0).
- [ ] Definir encaminhamento humano real (fila/tickets) e painel de atendimento.

### Entrega e publicação
- [ ] Teste ao vivo no WhatsApp e deploy 24h do MVP (VPS com Docker).
- [ ] Avaliar migração para a API oficial do WhatsApp Business da Meta antes de vender.
- [ ] Preparar README final com evidências reais de execução.

## Critério para considerar uma etapa concluída

Uma funcionalidade só deve ser marcada como concluída depois de implementada, testada e documentada. Registre limitações e resultados observados; não invente métricas ou resultados.
