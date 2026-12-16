# Semear a watchlist com os adversários já enfrentados (issue #65)

Decisão do usuário (2026-12-16): coletar os adversários do jogador de origem **sem publicá-los**; se algum pedir a própria tag, publicar todo o histórico já coletado. Origem: só `#2Q0YUJ09R`. Sem filtro por padrão ("todos os que enfrentei").

## O que muda no comportamento
- Os adversários entram em `players_watchlist` com `publicar = false` e `origem = 'adversario:#TAG'`. A coleta os consulta como a qualquer jogador (bronze e `fetch_log`), mas **nada deles vai para o bucket público**: nem `jogador/<TAG>.csv`, nem `.json`, nem `status/<TAG>.json`.
- A publicação encadeada, a diária (`publish`) e a reconciliação (`verify`) pulam quem tem `publicar = false`.
- Se um deles pedir a própria tag pela página, o job `pedidos` coloca `publicar = true`, publica o histórico completo já coletado (a listagem do bronze começa do início para quem não tem CSV) e grava o status `ativo`. Sem `GCS_BUCKET` e `PSEUDONYM_SECRET` no ambiente do job, a publicação fica para a rodada diária das 06:10.
- Nos arquivos públicos de outros jogadores, os adversários continuam pseudonimizados (`opponent_id`).

## Ordem de implantação (importa)
O código novo consulta as colunas novas; sem elas, a coleta e a publicação quebram.
1. **Neon:** aplicar as duas linhas novas do fim de `sql/schema.sql` (aditivas e reexecutáveis):
   ```sql
   ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS publicar BOOLEAN NOT NULL DEFAULT true;
   ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS origem   TEXT;
   ```
   Os jogadores atuais ficam com `publicar = true` (nada muda para eles).
2. **VM:** atualizar o código (`git pull` e `pip install -e .`), como nas outras mudanças.
3. **Simulação** (não grava nada; a saída só tem contagens):
   ```bash
   cd /opt/clash-royale-ingestion && set -a && . ./.env && set +a
   .venv/bin/python -m clash_royale_ingestion.semear_adversarios --origem 2Q0YUJ09R
   ```
   Confira o número de adversários distintos e quantos entrariam.
4. **Gravar:** repita o comando com `--gravar`. Os jogadores novos vencem na próxima rodada de 15 minutos.
5. **Conferir:** `SELECT count(*) FILTER (WHERE NOT publicar) FROM players_watchlist;` deve bater com o número gravado, e o bucket público **não** deve ganhar arquivos novos de adversários (`gsutil ls gs://data-royale-public/jogador/ | wc -l` antes e depois).
6. **Acompanhar por uma semana:** volume no bronze, `monitoring.fetch_daily`, `battle_gaps` e o custo, para decidir se o ritmo de coleta serve para tanta gente.

## Opções do script
`--min-confrontos N` (quem foi enfrentado N vezes ou mais), `--desde AAAA-MM-DD`, `--limite N` (os N mais enfrentados). Sem elas, todos.

## Tamanho esperado (estimativa, a confirmar com o dry-run)
Numa amostra real de 30 batalhas, os 30 adversários eram todos distintos. Com cerca de 200 batalhas do jogador de origem, são cerca de 200 jogadores novos (a lista passa de ~57 para ~260). Um objeto do bronze é gzip: o da amostra tem cerca de 13 KB (190 KB só descomprimido).

## Privacidade
A saída do script nunca mostra tags; as tags dos adversários só existem no bronze e, depois de semeadas, na tabela `players_watchlist`. Não as cole em issues, no chat nem em commits.
