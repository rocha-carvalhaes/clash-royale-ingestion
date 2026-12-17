# CLAUDE.md

Ingestão da camada bronze do `battlelog` da API do Clash Royale.
Fluxo: cron (VM e2-micro no GCP) → Python → GCS (corpo bruto, gzip) + Neon/Postgres (controle e monitoramento). Depois da coleta, o job `publish` gera um CSV por jogador no bucket público `data-royale-public`, lido pela página (`data-royale`). O bronze (`clash-royale-raw-battlelog`) é privado; os dois buckets ficam em `us-central1`.
Painel de monitoramento no Looker/Data Studio, alimentado por views SQL.

## Estado (2026-12-03): funcional

O fluxo roda sozinho: coleta adaptativa (ativo e pesado 1 h, lacuna 15 min, dormente até 24 h), bronze só com batalha nova, publicação encadeada (dado de até 1 h na página), reconciliação diária, Healthchecks (coleta, publicação e reconciliação) e cadastro de tag (endpoint no Cloud Run `data-royale-pedidos` → fila no bucket privado `data-royale-requests` → job `pedidos` na VM). Falta: procedimento de remoção (manual), análise dos pedidos recusados (#60) e o warehouse. Receita e recursos do endpoint em `docs/endpoint.md`; mudanças no GCP em `docs/mudancas-gcp.md`. **Nunca testar a fila com uma tag inventada** (pode existir no jogo e será ativada).

## Comandos

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest                                   # testes unitários, sem rede nem banco (usam httpx.MockTransport)
python -m clash_royale_ingestion.main    # uma execução; exige as variáveis do .env.example
```

Exit codes de `main`: `0` sucesso · `1` falha parcial (alguma tag falhou) · `2` fatal (403 = IP de saída não cadastrado na chave da API) ou erro inesperado.

## Estrutura

- `src/clash_royale_ingestion/main.py`: orquestra a execução (`run` → `_ingest`), calcula `RunStats`/status, grava `run_log`, avisa o Healthchecks.io.
- `api.py`: `ClashRoyaleClient` com throttle, retentativas com backoff exponencial (só para erros retentáveis) e `FetchResult`.
- `disjuntor.py` (issue #63): no modo `on`, depois de `API_OUTAGE_THRESHOLD` (5; 0 desliga) falhas seguidas da API (`server_error`, `timeout`, `network_error`) a rodada encerra cedo e quem não foi consultado entra na rodada seguinte; o motivo vai para `run_log.error_message` (`resumo_falhas`, por exemplo "36 falhas: 35×503, 1×500; API do jogo fora do ar..."). Como investigar falhas: `docs/investigar-falhas.md`.
- `errors.py`: `classify_status` (HTTP → `error_class`) e `is_retryable`. Valores de `error_class`: `timeout`, `network_error`, `rate_limited`, `forbidden`, `not_found`, `server_error`, `storage_error`, `http_<código>`.
- `storage.py`: `BronzeWriter` grava o corpo como veio (sem reserializar), comprimido, com `if_generation_match=0` (nunca sobrescreve).
- `paths.py`: nome do objeto `bronze/clash_royale/battlelog/dt=YYYY-MM-DD/hr=HH/tag=<TAG>/<fetch_id>.json.gz` (sempre em UTC); um por coleta **que trouxe batalha nova**.
- `repo.py`: acesso ao Postgres (`Repo`), reconexão com retry (`connect_with_retry`) e `battle_stats` (só leitura do corpo para contar batalhas).
- `battles.py`: transforma o corpo bruto do `battlelog` em linhas de CSV por batalha (chave `battle_id`, junção idempotente); colunas em `docs/csv-batalhas.md`.
- `pseudonym.py`, `stores.py` e `publish.py`: o job que publica o `jogador/<TAG>.csv` no **bucket público** (issue #29): lê o bronze, pseudonimiza (HMAC, sem nome de adversário), junta pelo `battle_id` e grava de forma incremental e idempotente (quem não tem batalhas guarda a marca em `estado/<TAG>`, sem CSV; o nome do jogador vai em `jogador/<TAG>.json`, fora do CSV); `python -m clash_royale_ingestion.publish [--tags A,B] [--dry-run]`; variáveis `PUBLIC_BUCKET` e `PSEUDONYM_SECRET`; log em `publish_log`. Bucket e primeira rodada: `infra/publicar_bucket.sh` e `deploy/primeira-rodada-cloudshell.md`.
- `endpoint.py` (cadastro de tag no Cloud Run, issue #18; `docs/endpoint.md`, `endpoint/Dockerfile`): `POST /pedidos` valida formato e Turnstile, limita a 5 pedidos novos por hora por origem (HMAC do IP, nunca gravado) e grava `pedidos/<TAG>.json` no bucket privado; **nunca fala com o Neon**. Repetir tag já pedida ou coletada não conta. **Não instalado.**
- `pedidos.py` (fila de pedidos de tag, issue #18): lê `pedidos/<TAG>.json` do bucket privado `REQUESTS_BUCKET` (gravado pelo endpoint no Cloud Run, que **nunca** fala com o Neon), valida o formato, confere na API do IP cadastrado e ativa o jogador (aprovação automática; a coleta normal faz a primeira consulta). Grava `status/<TAG>.json` no bucket público (`ativo`, `nao_encontrado`, `invalida` ou `indisponivel`; só a tag e o estado). Sem teto de jogadores: `MAX_PEDIDOS_POR_RODADA` (20) é vazão, o resto espera, os mais antigos primeiro; erro passageiro mantém o pedido (até 6 tentativas); 403 interrompe e preserva a fila. Roda na hora cheia; `HEALTHCHECK_REQUESTS_URL` opcional. **Ainda não instalado na VM.**
- `verify.py` (reconciliação, issue #45): confere, para cada jogador, se toda batalha dos objetos do bronze está no `jogador/<TAG>.csv` (recalcula o `battle_id` de tudo e compara). **Faltando** (no bronze e fora do CSV) é o problema e vira código de saída 1 e alerta; **sobrando** (no CSV e fora do bronze) é aceito, só contado. `--corrigir` republica do início quem tem batalha faltando; `--dias N` limita aos objetos recentes quando o bronze crescer; `--tags` não precisa do Neon. Grava `verify_log` e a view `monitoring.verify_summary`; avisa o Healthchecks em `HEALTHCHECK_VERIFY_URL` (resumo só com contagens e tags com problema). Roda uma vez por dia, depois da publicação.
- `publish.py` (publicação encadeada, issue #44): com `PUBLISH_AFTER_COLLECT=on` (exige `PUBLIC_BUCKET` e `PSEUDONYM_SECRET`), `main` publica logo depois da coleta, **no mesmo processo** (um único despertar do Neon), só dos jogadores consultados: `publicar_coletados` manda quem trouxe batalha nova pelo CSV e pelo JSON, e quem não trouxe só pelo JSON (`publicar_metadados`, sem ler CSV nem bronze). O `jogador/<TAG>.json` traz o nome e de quando são os dados (`collected_at`, `last_battle_at`, `battles`, `gap_suspected`; formato em `docs/csv-batalhas.md`). A rodada diária `publish` continua como rede de segurança e lê o mesmo do Neon (`Repo.player_freshness`). A publicação encadeada grava `publish_log` com `full_run = false` e, se falhar, deixa a coleta como `partial` (alerta), sem apagar o resultado dela.
- `semear_adversarios.py` (issue #65): adversários que o jogador de origem enfrenta entram na watchlist com `publicar = false` (**coletados, mas nunca publicados** no bucket público: nem CSV nem JSON; a publicação encadeada, a diária e a reconciliação os pulam). Carga inicial: `python -m clash_royale_ingestion.semear_adversarios --origem TAG [--gravar]` (dry-run por padrão; a saída só traz contagens, nunca tags). Contínua: com `SEED_OPPONENTS=on`, a coleta semeia os adversários das batalhas novas de quem tem `semear_adversarios = true` (só a origem semeia, sem cascata), com **teto** `TETO_ADVERSARIOS` (1000): passando dele, deixam de ser coletados os **enfrentados há mais tempo** (`motivo_saida = 'teto'`, histórico no bronze; voltam se forem enfrentados de novo; `'remocao'` nunca volta). Se um deles pedir a própria tag, `pedidos.py` liga `publicar` e publica todo o histórico coletado. **Aplicar `sql/schema.sql` no Neon antes de atualizar o código na VM** (colunas `publicar`, `origem`, `semear_adversarios`, `ultimo_confronto`, `motivo_saida`). Rodada acima de `RUN_SLOW_SECONDS` (720) termina `partial` com "rodada lenta" (aciona o Healthchecks). Passo a passo em `docs/semear-adversarios.md`.
- `schedule.py`: a **regra de agendamento da coleta adaptativa** (issue #42), função pura sem rede nem banco: dado o estado do jogador e o horário das batalhas, devolve quando consultar de novo. Faixas: ativo 1 h, pesado (≥ 40 batalhas/dia) 1 h como o ativo, lacuna 15 min, dormente (> 7 dias) dobrando até 24 h, falha recuando. Vencimentos de 1 h ou mais caem na hora cheia (um despertar do Neon por hora).
- `tags.py`: normalização/codificação de tags (`#ABC` ↔ `%23ABC` na URL, sem `#` no caminho do GCS).
- `healthcheck.py`: pings `/start` e `/<exit_code>` ao Healthchecks.io; falha de rede nunca derruba a ingestão.
- `config.py`: `Config.from_env()`. Variáveis obrigatórias: `CLASH_ROYALE_API_TOKEN`, `NEON_DSN`, `GCS_BUCKET`.
- `sql/schema.sql`: tabelas `players_watchlist`, `fetch_log`, `run_log`, `publish_log` (reexecutável; colunas novas via `ADD COLUMN IF NOT EXISTS`).
- `sql/monitoring.sql`: schema `monitoring` no Neon (views `ingestion_status`, `run_summary`, `player_health`, `fetch_daily`, `battle_gaps`), recriadas a cada execução. Aplicar depois de `schema.sql`.
- `sql/costs.bigquery.sql`: views de custo no BigQuery (`monitoring.cost_daily`, `monitoring.cost_summary`), aplicar com `bq query --use_legacy_sql=false`.
- `infra/provision.sh`: IP estático, VM, bucket com lifecycle (Nearline em 30 dias, Coldline em 180) e permissões da conta da VM no bronze.
- `deploy/crontab.example`: crons da VM. **Em produção desde 2026-12-03:** coleta `*/15` com `ADAPTIVE_MODE=on` (sai sem acordar o Neon quando nada venceu), publicação encadeada (`PUBLISH_AFTER_COLLECT=on`), publicação completa às 06:10 como rede de segurança, reconciliação às 06:30 e a fila de pedidos às :55. Backups dos crons anteriores ficam em `~` na VM (`crontab.antes-*.txt`).

## Coleta adaptativa (issue #42, plano em `data-royale#51`)

Variável `ADAPTIVE_MODE`: **`off`** (padrão, coleta diária de todos, como sempre), **`shadow`** (coleta todos e também calcula e grava `next_fetch_at`, para comparar com a simulação) e **`on`** (coleta só quem venceu; cron `*/15 * * * *`). No `on`, o arquivo `NEXT_DUE_FILE` guarda o próximo vencimento e o cron sai **sem acordar o Neon** nem avisar o Healthchecks se nada venceu (o plano gratuito do Neon tem 100 CU-h por mês e cada despertar custa ~0,02). Apagar o arquivo força uma passada. Sequência de implantação: aplicar `sql/schema.sql` (colunas aditivas) → `shadow` por 3 dias (comparar `monitoring.polling_daily` e as faixas no log `run_end`) → `on` com o cron de 15 min, com o comando de volta em `docs/mudancas-gcp.md`. O período do check do Healthchecks precisa passar a ~1 h de tolerância. Views novas: `monitoring.polling_daily` e `monitoring.schedule_lag`.

## Convenções e decisões

- O dado bruto da API é preservado exatamente como veio **e só é gravado quando a consulta traz batalha nova** (issue #43): com consultas de hora em hora, o corpo igual ao anterior não vira objeto. Toda consulta fica no `fetch_log`, com `gcs_uri` nulo quando não gravou; resposta que não é uma lista de batalhas é sempre gravada. A publicação usa como piso da listagem o início da última rodada completa com sucesso (menos 1 dia), porque a marca de um jogador parado não avança mais. Qualquer contagem ou métrica é derivada por leitura, sem alterar o objeto gravado.
- Falha no GCS não pode apagar o registro da chamada: vira `error_class = storage_error` em `fetch_log`.
- Um 403 aborta a execução inteira (IP não autorizado); as demais falhas contam por tag e resultam em status `partial`.
- `run_log.status`: `running`, `success`, `partial`, `fatal`, `crashed`. Uma linha `running` sem `finished_at` por muito tempo indica execução morta.
- Nas views, colunas em `snake_case` sem abreviação. Os nomes de exibição (ex.: "Duration (s)") ficam nos campos do Data Studio, porque o conector PostgreSQL quebra ao agregar colunas com espaço.
- Views de monitoramento ficam no schema `monitoring`, sem prefixo `vw_`. O papel `looker_studio_reader` lê só esse schema e é criado fora do git (a senha não é versionada).
- Os custos filtram `project.id = 'clash-royale-ingestion'`, pois a conta de faturamento paga outros projetos.
- Código, comentários, mensagens de log e commits são em português; identificadores em inglês.
- Mudanças de schema devem ser aditivas e reexecutáveis (`IF NOT EXISTS`, `OR REPLACE`).
- A conta de serviço da VM não tem papel no projeto, só nos buckets: `objectCreator` e `objectViewer` no bronze (não sobrescreve nem apaga) e `objectUser` no público. Um recurso novo do GCP usado pela VM exige permissão própria.

- Mudanças no GCP e na VM (permissões, APIs, buckets, cron) são registradas em `docs/mudancas-gcp.md`, que também traz como investigar e desfazer. Consulte-o diante de falha inesperada.

## Segredos

`.env` não é versionado (use `.env.example` como modelo). O DSN do Neon contém `&`, então vai entre aspas simples. Nunca commitar token da API, DSN ou URL de ping do Healthchecks.

## Registro de trabalho

Todo trabalho novo (feature, bug, task, mudança de schema ou infra) é registrado no GitHub Issues: https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues. **O agente é o responsável por esse registro**, usando a skill `registrar-trabalho` (`.claude/skills/registrar-trabalho/SKILL.md`): buscar issue existente, criar ou comentar antes de começar, citar `Refs #n` nos commits e fechar com um comentário de resultado ao concluir. Ao fim de cada resposta que muda o estado do trabalho, revisar as issues afetadas e atualizá-las (passo 7 da skill). **O quadro de issues (https://claude.ai/artifact/KmW7hB7HVdYtoP7DznHDRU) deve ser atualizado sempre que houver qualquer mudança nas issues**, com a skill `quadro-issues` (passo 8 da skill de registro). Tipos nativos: `Feature`, `Bug`, `Task`. Labels de área: `area:ingestion`, `area:sql`, `area:monitoring`, `area:costs`, `area:infra`, `area:warehouse` (dbt e modelos), `area:app` (página de analytics), `area:ai` (agentes, harness, skills); `data` para mudança de schema ou dados. Issues grandes viram sub-issues de uma issue guarda-chuva (hoje, #14: página de analytics com pedido de entrada na watchlist).

**Organização dos repositórios (decisão de 2026-11-29):** serão 3 repositórios (este, o warehouse com dbt e a página de analytics), criados só quando a fase de cada um começar. As issues ficam no repositório do código a que se referem, com um GitHub Project da conta como visão única, e as regras de roteamento estão na skill `registrar-trabalho`. Alternativa avaliada e adiada: monorepo com pastas `ingestion/`, `warehouse/` e `app/`.

**Princípios de produto (decisão de 2026-11-30):** o projeto é pragmático e 100% focado em batalhas. A página analisa e entrega o que o dado tem, sem prometer análises, e usa dados reais desde a primeira versão. Badges, temporadas e torneios estão fora de escopo. Não condicionar etapas a "confirmar campos" nem alertar sobre prometer análises: o usuário já decidiu.

**Nome do produto (decisão de 2026-11-30, substitui "Royale Log"):** "Data Royale". O usuário muda o nome na identidade visual se precisar. Os repositórios deixam explícita a conexão com dados: `data-royale` para a página (GitHub Pages), `data-royale-warehouse` para o warehouse e, se este repositório for renomeado, `data-royale-ingestion` (pendente na #22). O nome contém "Royale", parte do nome do jogo; o risco com a Fan Content Policy está registrado na #22. Não usar "Clash Royale" em domínios, contas ou nomes públicos novos.

## Pendências

**Para retomar o trabalho, leia `docs/retomada.md`** (e `data-royale/docs/retomada.md`, com a visão do projeto inteiro). A fonte da verdade é a lista de issues abertas, não este arquivo. Ao retomar o trabalho, comece listando as issues abertas (comandos `gh api` na skill `registrar-trabalho`).
