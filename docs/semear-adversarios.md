# Semear a watchlist com os adversários já enfrentados (issue #65)

Decisões do usuário (2026-12-16): coletar os adversários **sem publicá-los**; se algum pedir a própria tag, publicar todo o histórico já coletado; origem só `#2Q0YUJ09R`; todos os adversários, sem filtro; **semeadura contínua com teto**, e quando o teto enche, o adversário **enfrentado há mais tempo** sai para entrar o novo.

## O que muda no comportamento
- Os adversários entram em `players_watchlist` com `publicar = false` e `origem = 'adversario:#TAG'`. A coleta os consulta como a qualquer jogador (bronze e `fetch_log`), mas **nada deles vai para o bucket público**: nem `jogador/<TAG>.csv`, nem `.json`, nem `status/<TAG>.json`. A publicação encadeada, a diária (`publish`) e a reconciliação (`verify`) os pulam.
- Se um deles pedir a própria tag pela página, o job `pedidos` coloca `publicar = true`, publica o histórico completo já coletado e grava o status `ativo`. Sem `GCS_BUCKET` e `PSEUDONYM_SECRET` no ambiente do job, a publicação fica para a rodada diária das 06:10. Quem pediu a tag deixa de contar no teto e nunca sai.
- Nos arquivos públicos de outros jogadores, os adversários continuam pseudonimizados (`opponent_id`).

## Semeadura contínua e teto
- Com `SEED_OPPONENTS=on`, a coleta extrai os adversários das **batalhas novas** dos jogadores marcados como origem (`semear_adversarios = true`) e os insere como privados, sem reler o bronze e sem acordar o Neon a mais. **Só a origem semeia**: os adversários semeados não semeiam outros (senão a lista cresceria em cascata).
- Marcar a origem (uma vez, no Neon): `UPDATE players_watchlist SET semear_adversarios = true WHERE player_tag = '#2Q0YUJ09R';`
- **Teto** `TETO_ADVERSARIOS` (padrão **1000**) de adversários semeados ativos. Passando dele, saem os **enfrentados há mais tempo** (`ultimo_confronto`; sem ele, a data de entrada), com desempate pela tag. Sair é **parar de coletar** (`is_active = false`, `motivo_saida = 'teto'`): o histórico fica no bronze e nada é apagado.
- Um adversário que saiu pelo teto e é enfrentado de novo **volta** (e outro sai no lugar). Quem saiu por **pedido de remoção nunca volta**: para remover alguém, `UPDATE players_watchlist SET is_active = false, motivo_saida = 'remocao' WHERE player_tag = '#TAG';`. A semeadura só reativa `motivo_saida = 'teto'`.
- Jogadores públicos (clã, amigos, quem pediu a tag, a própria origem) não contam no teto e não saem.

## Por que o teto padrão é 1000 e não 1500
Os dados reais de `run_log` (7 dias, 58 jogadores) mostram que uma rodada com todos vencendo juntos leva cerca de **26 a 29 s**, ou **0,45 a 0,5 s por jogador** (a coleta é serial). A 1.500 adversários mais ~58 jogadores, o pior caso (a hora cheia, quando todos os de 1 h vencem juntos) seria de **cerca de 13 minutos**, perto do intervalo de 15 minutos do cron. Com 1.000, é de **cerca de 8,8 minutos**. Para subir o teto, é preciso paralelizar a coleta; não está feito. É estimativa: o alerta abaixo confere com dados reais.

## Alerta de rodada lenta
Se uma rodada passar de `RUN_SLOW_SECONDS` (padrão 720 s, 12 minutos, 80% do intervalo do cron; 0 desliga), ela termina como `partial` com a mensagem "rodada lenta: X min para N jogadores". Isso: (1) manda o ping de falha ao Healthchecks, que avisa pelos canais configurados lá; (2) deixa `run_log.status = partial` e `error_message`, que o painel mostra como "Degraded" com o texto em `last_error`; (3) registra o evento `run_slow` no log da VM. Só dispara quando a rodada **termina**: uma rodada travada é pega pelo alerta de "não rodou" do Healthchecks (tolerância de cerca de 1 hora). **Use `flock -n` na linha do cron da coleta** (ver `deploy/crontab.example`) para que uma rodada lenta não seja ultrapassada pela seguinte.

## Efeito nas análises (importante)
Como o grupo roda, **o histórico de cada adversário cobre só o período em que ele esteve na lista**. Serve para análises de amostra ("como jogam jogadores do nível dos meus adversários"); **não serve** para o histórico longo de um adversário específico. A composição da amostra também acompanha os seus adversários recentes.

## Carga inicial (script) e implantação (a ordem importa)
O código novo consulta as colunas novas; sem elas, a coleta e a publicação quebram.
1. **Neon:** aplicar as linhas novas do fim de `sql/schema.sql` (aditivas e reexecutáveis): `publicar`, `origem`, `semear_adversarios`, `ultimo_confronto` e `motivo_saida`. Os jogadores atuais ficam com `publicar = true`.
2. **VM:** atualizar o código (`git pull` e `pip install -e .`). No `.env`: `SEED_OPPONENTS=on` (só depois da carga inicial), `TETO_ADVERSARIOS` e `RUN_SLOW_SECONDS` se quiser outros valores. Acrescentar `flock -n` na linha do cron da coleta.
3. **Simulação da carga inicial** (não grava nada; a saída só tem contagens):
   ```bash
   cd /opt/clash-royale-ingestion && set -a && . ./.env && set +a
   .venv/bin/python -m clash_royale_ingestion.semear_adversarios --origem 2Q0YUJ09R
   ```
4. **Gravar:** repita com `--gravar`. O que passar do teto já sai (os enfrentados há mais tempo). Os novos vencem na próxima rodada de 15 minutos; a primeira rodada com ~200 jogadores novos leva uns 1 a 2 minutos.
5. **Ligar a contínua:** marcar a origem (SQL acima) e pôr `SEED_OPPONENTS=on` no `.env`.
6. **Conferir:** `SELECT count(*) FILTER (WHERE NOT publicar AND is_active) FROM players_watchlist;` e que o bucket público **não** ganhou arquivos de adversários (`gsutil ls gs://data-royale-public/jogador/ | wc -l` antes e depois). Acompanhar uma semana: volume no bronze, `monitoring.fetch_daily`, `battle_gaps`, duração das rodadas e custo.

## Opções do script
`--min-confrontos N`, `--desde AAAA-MM-DD`, `--limite N`. Sem elas, todos.

## Tamanho e custo (estimativa)
Na amostra real, 30 batalhas tinham 30 adversários distintos; com ~8 batalhas por dia, entram ~8 adversários por dia. Um objeto do bronze é gzip: ~13 KB (190 KB só descomprimido). Com ~1.000 adversários e ~5 objetos por dia cada, são ~65 MB por dia e ~150 mil gravações por mês, o que dá menos de um dólar por mês em gravações e armazenamento (tabela de preços do GCS, estimativa); as consultas à API não custam. Medir após uma semana.

## Privacidade
A saída do script nunca mostra tags; as tags dos adversários só existem no bronze e, depois de semeadas, na tabela `players_watchlist`. Não as cole em issues, no chat nem em commits.
