# Retomada: ingestão e dados

> **Atualização de 2026-12-03:** a coleta adaptativa, a publicação encadeada, a reconciliação e o cadastro de tag (endpoint, fila e job) estão **em produção**. O estado completo e o que falta estão em `data-royale/docs/retomada.md` e no `CLAUDE.md` deste repositório (seção "Estado"); o texto abaixo é de 2026-12-01 e fica como histórico.

Atualizado no computador, com acesso ao GCP. A visão do projeto inteiro está em `data-royale/docs/retomada.md` (repositório da página). Aqui, só o que é deste repositório. **A fonte da verdade são as issues abertas e os comentários delas.**

## Decisões do usuário (2026-12-01)
- **Bucket público do Google (opção A)** para os CSV por jogador; **sem servidor intermediário**. O servidor que o usuário já tem para outro app **está fora do projeto**.
- Proteções do bucket: leitura pública **sem listagem** (permissão de baixar pelo nome, sem listar; confirmar o papel exato do Google ao criar), `Cache-Control` curto nos arquivos, **alerta de orçamento** no Google Cloud e CORS só para o domínio da página. Se o tráfego ou o custo incomodar, o próximo passo é um CDN na frente (a página só troca o `VITE_DADOS_URL`).
- **Pseudonimizar os adversários no CSV público:** `opponent_name` sai; `opponent_tag` e `teammate_tag` viram um identificador estável por HMAC com um segredo guardado só no ambiente da ingestão (hash simples seria reversível). A tag do próprio jogador continua no nome do arquivo. O segredo precisa ser mantido (se mudar, os identificadores novos deixam de bater com os antigos).
- O **job roda na VM depois de cada coleta** (não é manual).
- O endpoint de **cadastro de tags (#18, #12)** continua sendo uma função serverless que só enfileira, não o servidor existente.

## Estado
- A ingestão (cron, bronze no GCS, controle no Neon, monitoramento) está de pé.
- Bucket público `data-royale-public` (`us-central1`) criado: leitura pelo nome, sem listagem, CORS só para a página. Segredo `pseudonym-secret` no Secret Manager.
- Alerta de orçamento de R$ 5 por mês no projeto (avisos em 50 %, 90 % e 100 %).
- Ciclo de vida do bucket público (decisão de 2026-12-01): **nenhuma regra**; fica a exclusão reversível de 7 dias.
- Primeira rodada feita e site publicado com dados reais (`VITE_DADOS_URL` definida no `data-royale`).
- Job na VM: cron às 06:10 UTC, tabela `publish_log` no Neon. Execução disparada pelo cron conferida em 2026-12-01 (agendamento temporário, já removido). #29 concluída.
- Um jogador da watchlist vem com `battlelog` vazio em todas as coletas e não gera arquivo; a tag foi confirmada pelo usuário (jogador inativo). A correção para não reler o bronze (#33) está na VM.
- Permissões da VM (#32, concluída): sem papel no projeto; só `objectCreator` e `objectViewer` no bronze e `objectUser` no público.
- Modos conferidos no bronze real: Ladder, um ranqueado 1 contra 1 e 2 contra 2. Sem empates na amostra.

## O que fazer aqui (ordem)
1. **Conferir as colunas** com empates e outros modos; confirmar o significado de `evolutionLevel` e do `null` em `princessTowersHitPoints`.
2. **#13 (VM liga e desliga) e #16 (watchlist aberta):** a API devolve só ~30 batalhas por coleta; coleta diária perde as do meio de quem joga mais que isso (`monitoring.battle_gaps` mede).
3. **#18 (pedido de entrada na watchlist):** endpoint que só enfileira (formato, limite, captcha); a validação de existência do jogador é feita aqui, do IP cadastrado na chave da API.

## Cuidados
- **Nunca commitar amostras do bronze** (nomes e tags de jogadores), token, DSN ou URL de ping.
- Convenções do `CLAUDE.md` deste repositório (português; mudanças de schema aditivas; o bruto nunca é alterado) e o registro de trabalho em issues, com atualização do quadro.
