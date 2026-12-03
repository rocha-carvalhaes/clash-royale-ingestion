# clash-royale-ingestion

**Keeps the battles the Clash Royale API forgets and hands the history to the page, ready to read.**
*Guarda as batalhas que a API do Clash Royale esquece e entrega o histórico pronto para a página.*

[English](#english) · [Português](#português)

---

## English

> **Live and working.** The pipeline runs unattended: active players are refreshed **within 1 hour**, every battle in the bronze is checked against the published file **every day**, and anyone can ask the page to **start keeping their tag**.

```mermaid
flowchart LR
  API[Game API] -->|every hour| COL[Collect<br/>e2-micro VM]
  COL -->|raw body, only new battles| B[(bronze<br/>private GCS)]
  COL -->|control and monitoring| N[(Neon<br/>Postgres)]
  COL -->|chained| PUB[Publish]
  B --> PUB
  PUB -->|CSV and JSON per player| P[(public bucket)]
  P --> W[data-royale page]
  W -->|tag request + captcha| EP[Cloud Run endpoint]
  EP -->|queue file| Q[(private requests bucket)]
  Q -->|read hourly| COL
  N --> M[Monitoring dashboard]
```

### What it is
- The API returns only each player's last **~30 battles**. Heavy players lose the rest.
- This repository **collects, stores the raw data untouched** and **publishes** one file per player for the page to read.
- **Adaptive collection:** active players hourly, heavy players every 15 min, players who stopped spaced out up to 24 h. All hourly players are due at the same minute, so the database wakes once an hour.
- **New players enter by themselves:** the page sends a tag request (captcha first); the VM checks it against the game API and starts collecting.
- It runs on a free-tier Google Cloud VM, with a net cost of **R$ 0**. The request endpoint (Cloud Run, capped at 2 instances) is expected to stay inside the free tier; to be confirmed with the first bill.

### What runs and when

| Job | Does | When |
|---|---|---|
| **Collect** (`main`) | Queries only the players that are due; saves the raw body to bronze **only when there is a new battle**; publishes the ones it queried, in the same run | cron every 15 min; active players at the top of each hour |
| **Publish** (`publish`) | Full run: bronze into CSV, pseudonymizes, merges, writes to the public bucket | daily 06:10 UTC, as a safety net |
| **Reconcile** (`verify`) | Checks that every battle in bronze is in the published CSV (`--corrigir` republishes) | daily 06:30 UTC |
| **Requests** (`pedidos`) | Reads the tag request queue, validates against the API, activates the player, writes the status | hourly at :55 |
| **Monitoring** | Neon views (`monitoring.*`), Healthchecks.io for "did not run" (collect, publish and reconcile) and a synthetic monitor in `data-royale` | continuous |

### What comes out

| File | Where | Content |
|---|---|---|
| `bronze/clash_royale/battlelog/dt=…/hr=…/tag=…/<id>.json.gz` | **private** bucket | The API body exactly as received. Never overwritten. |
| `jogador/<TAG>.csv` | **public** bucket | One row per battle (34 columns, see [`docs/csv-batalhas.md`](docs/csv-batalhas.md) and the [contract](docs/contrato-csv.json)). |
| `jogador/<TAG>.json` | **public** bucket | `{"name", "collected_at", "last_battle_at", "battles", "gap_suspected"}`: the player's name and when the data is from. |
| `status/<TAG>.json` | **public** bucket | `{"status", "updated_at"}` of a tag request: `ativo`, `nao_encontrado`, `invalida` or `indisponivel`. |
| `pedidos/<TAG>.json` | **private** bucket `data-royale-requests` | The queued request (tag and time; no IP). Written by the Cloud Run endpoint, deleted once served. |

The public file is **incremental and idempotent**: merging uses `battle_id`, so running twice duplicates nothing, and published history is never lost.

### Privacy
- **Opponents have no name or tag** in the public files: they become a stable identifier by **HMAC**, with a secret kept in Secret Manager.
- ⚠️ The secret **must not change**: new identifiers would stop matching the old ones.
- The public bucket allows reading by name, **no listing**, and CORS only for the site.
- Never in git: API token, Neon DSN, Healthchecks URL, the pseudonymization secret and bronze samples.

### Monitoring and cost

| What | How |
|---|---|
| Collection health | `monitoring.ingestion_status` (Healthy, Degraded, Failing, Overdue) |
| Run history | `monitoring.run_summary`, `fetch_daily`, `player_health` |
| Possibly lost battles | `monitoring.battle_gaps`, `fetch_log.gap_suspected` |
| Bronze → CSV integrity | `verify` daily; `monitoring.verify_summary` |
| Polling and delay | `monitoring.polling_daily`, `monitoring.schedule_lag` |
| "Did not run" alert | Healthchecks.io (collect, publish and reconcile) |
| Page end to end | synthetic monitor in `data-royale` (every 6 h) |
| Cost | BigQuery views (`sql/costs.bigquery.sql`); budget alert of R$ 5 per month |

Net cost measured over the last 30 days: **R$ 0** (the `e2-micro` VM fits the free tier). The VM is reached **only through the IAP tunnel**; SSH open to the internet was closed.

### Running locally
```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest                                   # no network, no database
python -m clash_royale_ingestion.main    # one collection (needs the .env.example variables)
python -m clash_royale_ingestion.publish --dry-run   # shows what it would publish, writes nothing
```
`main` exits with **0** (ok), **1** (partial failure) or **2** (fatal, for example a 403 from an unauthorized IP). `publish` uses the same codes.

### Deploying
1. `PROJECT=… BUCKET=… ./infra/provision.sh`: static IP, `e2-micro` VM and the bronze bucket with lifecycle.
2. Register the VM's IP at developer.clashroyale.com (the key is tied to it).
3. `bash infra/publicar_bucket.sh <project> <bucket> <page-origin>`: public bucket and CORS. The pseudonymization secret goes to Secret Manager; the first run is in [`deploy/primeira-rodada-cloudshell.md`](deploy/primeira-rodada-cloudshell.md) (Portuguese).
4. Apply `sql/schema.sql` and then `sql/monitoring.sql` in Neon; insert the tags into `players_watchlist`.
5. On the VM: clone, create the venv, copy `.env.example` to `.env` and install the cron ([`deploy/crontab.example`](deploy/crontab.example)).

Every change to Google Cloud or the VM goes into [`docs/mudancas-gcp.md`](docs/mudancas-gcp.md), with how to investigate and how to undo (Portuguese).

### Layout
```
src/clash_royale_ingestion/
  main.py        orchestrates collection and writes run_log
  api.py         API client (rate limit, retries)
  storage.py     writes raw data to bronze, never overwriting
  battles.py     raw → CSV rows
  schedule.py    when to query each player (adaptive rule, pure function)
  publish.py     CSV and JSON into the public bucket (incremental, chained)
  verify.py      daily bronze → CSV reconciliation
  pedidos.py     tag request queue (VM side of the signup)
  endpoint.py    Cloud Run endpoint that receives the requests
  pseudonym.py   HMAC of opponents
  repo.py        Postgres (watchlist, fetch_log, run_log, publish_log)
sql/             schema, monitoring and cost views
infra/ deploy/   provisioning and cron
endpoint/        Dockerfile and build of the Cloud Run endpoint
docs/            CSV format and contract, endpoint, GCP changes, handover
tests/           pytest
```

### Where we are

- [x] Adaptive collection, bronze only with new battles, chained publishing (running since 2026-12-03)
- [x] CSV and JSON per player, opponents pseudonymized, CSV contract
- [x] Daily reconciliation bronze → CSV, Healthchecks on collect, publish and reconcile
- [x] New-tag request: Cloud Run endpoint, Turnstile, private queue, VM job and status (live)
- [x] ~57 players on the watchlist, the VM with no open SSH and reached only through IAP
- [ ] **Removal on request** is still manual (a command is planned)
- [ ] **Analysis of refused requests** ([#60](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/60))
- [ ] dbt warehouse (`data-royale-warehouse` repository, not created yet)

Conventions, decisions and the work log are in [`CLAUDE.md`](CLAUDE.md) and [`docs/retomada.md`](docs/retomada.md) (Portuguese). Code, comments and commits are in Portuguese; identifiers in English.

### Project repositories

| Repository | Role |
|---|---|
| **`clash-royale-ingestion`** (this one) | Collection, publishing, reconciliation, the request queue and endpoint, costs and monitoring |
| [`data-royale`](https://github.com/rocha-carvalhaes/data-royale) | The page |
| `data-royale-warehouse` | dbt warehouse (not created yet) |

---

## Português

> **No ar e funcionando.** O pipeline roda sozinho: quem joga é atualizado **em até 1 hora**, toda batalha do bronze é conferida contra o arquivo publicado **todo dia**, e qualquer pessoa pode pedir pela página para **começarmos a guardar a sua tag**.

```mermaid
flowchart LR
  API[API do jogo] -->|a cada hora| COL[Coleta<br/>VM e2-micro]
  COL -->|corpo bruto, só batalha nova| B[(bronze<br/>GCS privado)]
  COL -->|controle e monitoramento| N[(Neon<br/>Postgres)]
  COL -->|encadeada| PUB[Publicação]
  B --> PUB
  PUB -->|CSV e JSON por jogador| P[(bucket público)]
  P --> W[Página data-royale]
  W -->|pedido de tag + captcha| EP[Endpoint no Cloud Run]
  EP -->|arquivo na fila| Q[(bucket privado de pedidos)]
  Q -->|lido a cada hora| COL
  N --> M[Painel de monitoramento]
```

### O que é
- A API só devolve as últimas **~30 batalhas** de cada jogador. Quem joga bastante perde o resto.
- Este repositório **coleta, guarda o dado bruto sem alterar** e **publica** um arquivo por jogador que a página lê.
- **Coleta adaptativa:** quem joga é consultado de hora em hora, quem joga muito a cada 15 min e quem parou de forma cada vez mais espaçada, até 24 h. Todos os de hora em hora vencem no mesmo minuto, então o banco acorda uma vez por hora.
- **Jogador novo entra sozinho:** a página manda o pedido da tag (com captcha); a VM confere na API do jogo e começa a coletar.
- Roda numa VM gratuita do Google Cloud, com custo líquido de **R$ 0**. O endpoint dos pedidos (Cloud Run, no máximo 2 instâncias) deve ficar no nível gratuito; a confirmar com a primeira fatura.

### O que roda e quando

| Job | Faz | Quando |
|---|---|---|
| **Coleta** (`main`) | Consulta só quem venceu; grava o corpo bruto no bronze **só quando há batalha nova**; publica quem consultou, na mesma execução | cron a cada 15 min; quem joga, na hora cheia |
| **Publicação** (`publish`) | Rodada completa: bronze em CSV, pseudonimiza, junta e grava no bucket público | 1× por dia, 06:10 UTC, como rede de segurança |
| **Reconciliação** (`verify`) | Confere se toda batalha do bronze está no CSV publicado (`--corrigir` republica) | 1× por dia, 06:30 UTC |
| **Pedidos** (`pedidos`) | Lê a fila de pedidos de tag, valida na API, ativa o jogador e grava o status | de hora em hora, às :55 |
| **Monitoramento** | Views no Neon (`monitoring.*`), Healthchecks.io para "não rodou" (coleta, publicação e reconciliação) e um monitor sintético no `data-royale` | contínuo |

### O que sai daqui

| Arquivo | Onde | Conteúdo |
|---|---|---|
| `bronze/clash_royale/battlelog/dt=…/hr=…/tag=…/<id>.json.gz` | bucket **privado** | Corpo bruto da API, exatamente como veio. Nunca é sobrescrito. |
| `jogador/<TAG>.csv` | bucket **público** | Uma linha por batalha (34 colunas, ver [`docs/csv-batalhas.md`](docs/csv-batalhas.md) e o [contrato](docs/contrato-csv.json)). |
| `jogador/<TAG>.json` | bucket **público** | `{"name", "collected_at", "last_battle_at", "battles", "gap_suspected"}`: o nome do jogador e de quando são os dados. |
| `status/<TAG>.json` | bucket **público** | `{"status", "updated_at"}` de um pedido de tag: `ativo`, `nao_encontrado`, `invalida` ou `indisponivel`. |
| `pedidos/<TAG>.json` | bucket **privado** `data-royale-requests` | O pedido na fila (tag e hora; sem IP). Gravado pelo endpoint no Cloud Run e apagado depois de atendido. |

O arquivo público é **incremental e idempotente**: a junção usa o `battle_id`, então rodar duas vezes não duplica nada, e o histórico já publicado nunca se perde.

### Privacidade
- **Adversários não têm nome nem tag** nos arquivos públicos: viram um identificador estável por **HMAC**, com um segredo guardado no Secret Manager.
- ⚠️ O segredo **não pode ser trocado**: os identificadores novos deixariam de bater com os antigos.
- O bucket público tem leitura pelo nome, **sem listagem**, e CORS só para o site.
- Nunca vão para o git: token da API, DSN do Neon, URL do Healthchecks, segredo da pseudonimização e amostras do bronze.

### Monitoramento e custo

| O quê | Como |
|---|---|
| Saúde da coleta | `monitoring.ingestion_status` (Healthy, Degraded, Failing, Overdue) |
| Histórico de execuções | `monitoring.run_summary`, `fetch_daily`, `player_health` |
| Batalhas possivelmente perdidas | `monitoring.battle_gaps`, `fetch_log.gap_suspected` |
| Integridade bronze → CSV | `verify` diário; `monitoring.verify_summary` |
| Ritmo e atraso | `monitoring.polling_daily`, `monitoring.schedule_lag` |
| Alerta de "não rodou" | Healthchecks.io (coleta, publicação e reconciliação) |
| Página de ponta a ponta | monitor sintético no `data-royale` (a cada 6 h) |
| Custo | views no BigQuery (`sql/costs.bigquery.sql`); alerta de orçamento de R$ 5 por mês |

Custo líquido medido nos últimos 30 dias: **R$ 0** (a VM `e2-micro` cabe no nível gratuito). A VM é acessada **só pelo túnel IAP**; o SSH aberto para a internet foi fechado.

### Rodando local
```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest                                   # sem rede nem banco
python -m clash_royale_ingestion.main    # uma coleta (exige as variáveis do .env.example)
python -m clash_royale_ingestion.publish --dry-run   # mostra o que publicaria, sem gravar
```
`main` termina com **0** (ok), **1** (falha parcial) ou **2** (fatal, por exemplo 403 de IP não autorizado). O `publish` usa os mesmos códigos.

### Implantar
1. `PROJECT=… BUCKET=… ./infra/provision.sh`: IP estático, VM `e2-micro` e bucket do bronze com ciclo de vida.
2. Cadastrar o IP da VM em developer.clashroyale.com (a chave é presa a ele).
3. `bash infra/publicar_bucket.sh <projeto> <bucket> <origem-da-página>`: bucket público e CORS. O segredo da pseudonimização vai para o Secret Manager; a primeira rodada está em [`deploy/primeira-rodada-cloudshell.md`](deploy/primeira-rodada-cloudshell.md).
4. Aplicar `sql/schema.sql` e depois `sql/monitoring.sql` no Neon; inserir as tags em `players_watchlist`.
5. Na VM: clonar, criar o venv, copiar `.env.example` para `.env` e instalar o cron ([`deploy/crontab.example`](deploy/crontab.example)).

Toda mudança no Google Cloud ou na VM entra em [`docs/mudancas-gcp.md`](docs/mudancas-gcp.md), com como investigar e como desfazer.

### Estrutura
```
src/clash_royale_ingestion/
  main.py        orquestra a coleta e grava run_log
  api.py         cliente da API (limite de ritmo, retentativas)
  storage.py     grava o bruto no bronze, sem sobrescrever
  battles.py     bruto → linhas de CSV
  schedule.py    quando consultar cada jogador (regra adaptativa, função pura)
  publish.py     CSV e JSON no bucket público (incremental, encadeada)
  verify.py      reconciliação diária bronze → CSV
  pedidos.py     fila de pedidos de tag (lado da VM do cadastro)
  endpoint.py    endpoint do Cloud Run que recebe os pedidos
  pseudonym.py   HMAC dos adversários
  repo.py        Postgres (watchlist, fetch_log, run_log, publish_log)
sql/             schema, views de monitoramento e de custo
infra/ deploy/   provisionamento e cron
endpoint/        Dockerfile e build do endpoint do Cloud Run
docs/            formato e contrato do CSV, endpoint, mudanças no GCP, retomada
tests/           pytest
```

### Onde estamos

- [x] Coleta adaptativa, bronze só com batalha nova, publicação encadeada (rodando desde 2026-12-03)
- [x] CSV e JSON por jogador, adversários pseudonimizados, contrato do CSV
- [x] Reconciliação diária bronze → CSV, Healthchecks na coleta, na publicação e na reconciliação
- [x] Pedido de tag nova: endpoint no Cloud Run, Turnstile, fila privada, job na VM e status (no ar)
- [x] ~57 jogadores na watchlist, a VM sem SSH aberto e acessada só pelo túnel IAP
- [ ] **Remoção sob pedido** ainda é manual (um comando está planejado)
- [ ] **Análise dos pedidos recusados** ([#60](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/60))
- [ ] Warehouse com dbt (repositório `data-royale-warehouse`, ainda não criado)

Convenções, decisões e o registro de trabalho estão no [`CLAUDE.md`](CLAUDE.md) e em [`docs/retomada.md`](docs/retomada.md). Código, comentários e commits em português; identificadores em inglês.

### Repositórios do projeto

| Repositório | Papel |
|---|---|
| **`clash-royale-ingestion`** (este) | Coleta, publicação, reconciliação, fila e endpoint de pedidos, custos e monitoramento |
| [`data-royale`](https://github.com/rocha-carvalhaes/data-royale) | A página |
| `data-royale-warehouse` | Warehouse com dbt (ainda não criado) |

---

> This project is unofficial and is not endorsed by Supercell. See Supercell's Fan Content Policy: www.supercell.com/fan-content-policy.
