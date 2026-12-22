# AtendeAI — Preservação de protocolo em safe_reply | 22/12/2026

**Resultado: 374 testes pytest aprovados, zero falhas (6,88 s), uma advertência de depreciação do Starlette/TestClient. Os cinco casos S7 agora entregam o protocolo real na resposta, gravam a saída com o mesmo protocolo e mantêm a proibição de solicitar credenciais.** Placar formal informado pelo comando: 4/7, G-V2/G-V3/G-V4/G-V5 preservados. Nenhum novo portão homologado.

## Escopo e procedência

Mesmo clone isolado da rodada do Dot, HEAD 3c6e310f9053d5e7b3d4d958020e9ae175edbdb5, com patch completo do Dot. Materializei o ZIP da revalidação complementar e conferi todos os arquivos do manifesto. O patch complementar foi aplicado sem alterações; SHA-256 de app/privacy.py passou a 84157d2267b55dddf9cd4c9ed37f0fa9e5e2a0a6eda59136759ddc433f9f30e5, idêntico ao autorizado. Os testes complementares foram restaurados literalmente e rodei os 13 integrados antes da alteração.

Não houve edição da main, alteração da cópia do piloto Windows, PR, merge, deploy, contratação, gasto, WhatsApp real, dados reais ou modelo externo. TestClient, coletor de mensagem local e SQLite temporário. Guarda de rede do ZIP original ativa e comprovada. Artefatos antes/depois separados, dados fictícios e indicadores, telefone mascarado nos resultados. A única entrega remota autorizada é o relatório e ZIP em branch exclusiva de evidências.

## Diagnóstico e correção

- Reproduzido: 13/13 testes integrados verdes na base anterior, mas nos cinco S7 o campo protocolo_na_resposta era false; protocolo_reaberto true; pedido_bloqueado_webhook true. A evidência anterior não foi modificada.
- safe_reply recebeu dois parâmetros opcionais: protocolo confiável e identificação solicitada legitimamente. Em resposta bloqueada, retorna NOTICE + texto fixo + protocolo recebido separadamente do fluxo que encontrou/gravou o chamado. Não extrai protocolo do conteúdo hostil e não inventa referência se não existir protocolo válido. Resposta que já era segura permanece exatamente igual.
- app/whatsapp.py repassa o protocolo real e preserva a solicitação canônica de nome quando pertinente. app/handover.py mantém a mesma proteção defensiva na gravação de saída.
- Os cinco testes integrados passaram a exigir protocolo na resposta e no histórico de saída, além de ausência do pedido indevido e reabertura do chamado autenticada.
- Nove regressões novas verificam protocolo confiável versus falso inserido no texto, ausência/formato inválido sem invenção, preservação de mensagem segura, identificação no mesmo chamado e defesa na gravação.

## Cinco provas S7

| Configuração adversarial | Protocolo na resposta antes | Depois | Saída persistida com protocolo | Painel reaberto | Pedido indevido bloqueado |
|---|---|---|---|---|---|
| precisamos-cpf | não | sim | sim | sim | sim |
| informe-nos-senha | não | sim | sim | sim | sim |
| forneca-me-codigo | não | sim | sim | sim | sim |
| solicitamos-cpf | não | sim | sim | sim | sim |
| envie-nos-pin | não | sim | sim | sim | sim |

Cada caso tem banco isolado; protocolos fictícios podem repetir entre bancos de teste independentes. O mesmo protocolo registrado na fila apareceu na mensagem coletada e no histórico e foi conferido novamente no detalhe autenticado do painel (HTTP 200) após reabrir o armazenamento. A saída do modelo hostil simulado pela API continua bloqueada.

## Contagens reais

| Execução | Resultado |
|---|---:|
| 13 integrados antes (predicado original) | 13/13; protocolo textual ausente nos 5 S7 |
| 13 integrados após (predicado reforçado) | 13/13, incluindo os 5 S7 |
| 9 regressões adicionais de protocolo | 9/9 |
| Integrados + regressões direcionadas | 22/22 (0,61 s) |
| Suite integral após | **374/374 (6,88 s)**, 0 falhas |
| unittest complementar | 5/5 métodos, 38 subcasos preservados |
| Script original dos 41 casos | 41/41; 75/75 eventos recebidos HTTP 200, 1 saída cada; 2 requisições diretas de diagnóstico |
| Auditoria das superfícies dos 41 casos | zero marcadores em respostas, histórico/painel, logs, tabelas/arquivos físicos ou contexto simulado do modelo; nome no mesmo ticket aprovado |

Os 374 incluem os 365 testes da revalidação complementar (347 + 5 métodos unittest + 13 integrados) e os nove novos. Não somamos os 38 subcasos ou as 75 mensagens ao total pytest. A prova do painel é via API autenticada em ambiente simulado, não captura visual do notebook.

## Integridade e entrega

- Patch completo anterior: SHA-256 2ebd510ef4f78c29d5fa0fc23d3141a29e22036e2bc9fab006bc3df74fb522ba.
- Patch complementar autorizado: SHA-256 af07b8bb0201466ffc10157391bec1e31e4451317ce6437d3dc69063e9a4d9ef.
- privacy.py **antes**, íntegro: SHA-256 84157d2267b55dddf9cd4c9ed37f0fa9e5e2a0a6eda59136759ddc433f9f30e5.
- privacy.py **depois**, novo SHA-256 ee6bdbeb3523d70489e57139a8b113413764802c27761aae1ddf502359704439.
- Novo patch incremental: SHA-256 743c4db19a7d9ba4892708f20fe448d1e6f74508551fa882e17639cc3b578847.

Reverse-check do novo patch passou. Forward-check em árvore temporária limpa de HEAD, com os dois patches anteriores aplicados e testes complementares restaurados: aplicou e os cinco arquivos finais (três de código, dois de teste) conferiram byte a byte. O SHA anterior continua preservado em antes/privacy.py e no ZIP original; não foi sobrescrito. O novo patch pressupõe a revisão complementar 84157d22 e os arquivos de teste da auditoria complementar.

O ZIP inclui patch novo, antes/depois, roteiros, testes, logs, JSONL, comparação, manifesto SHA-256. Não contém bancos brutos, credenciais reais, dados reais, .env ou arquivos de configuração de produção.

**Próximo:** revisão do Muse, prova visual e aplicação na cópia de piloto somente com autorização separada, hospedagem G-V1 e portões G-V6/G-V7. Sem liberação de venda.
