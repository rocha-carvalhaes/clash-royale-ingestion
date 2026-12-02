# clash-royale-ingestion

**Keeps the battles the Clash Royale API forgets and hands the history to the page, ready to read.**
*Guarda as batalhas que a API do Clash Royale esquece e entrega o histórico pronto para a página.*

[English](#english) · [Português](#português)

---

## English

```mermaid
flowchart LR
  API[Game API] -->|each cycle| COL[Collect<br/>e2-micro VM]
  COL -->|raw body, gzip| B[(bronze<br/>private GCS)]
  COL -->|control and monitoring| N[(Neon<br/>Postgres)]
  B --> PUB[Publish]
  PUB -->|CSV and JSON per player| P[(public bucket)]
  P --> W[data-royale page]
  N --> M[Monitoring dashboard]
```

### What it is
- The API returns only each player's last **~30 battles**. Heavy players lose the rest.
- This repository **collects, stores the raw data untouched** and **publishes** one file per player for the page to read.
- It runs on a free-tier Google Cloud VM, with a net cost of **R$ 0**.

### What runs and when

| Job | Does | When today |
|---|---|---|
| **Collect** (`main`) | Queries each watchlist player's `battlelog` and writes the raw body to bronze | Once a day, 06:00 UTC |
| **Publish** (`publish`) | Turns bronze into CSV, pseudonymizes, merges with what exists and writes to the public bucket | Once a day, 06:10 UTC |
| **Monitoring** | Neon views (`monitoring.*`) for the dashboard, plus Healthchecks.io for "did not run" | continuous |

> **Changing:** collection is becoming **adaptive** (hourly for players, every 15 min for heavy players, and spaced out for the ones who stopped), so the page stays fresh. Plan in [`data-royale#51`](https://github.com/rocha-carvalhaes/data-royale/issues/51).

### What comes out

| File | Where | Content |
|---|---|---|
| `bronze/clash_royale/battlelog/dt=…/hr=…/tag=…/<id>.json.gz` | **private** bucket | The API body exactly as received. Never overwritten. |
| `jogador/<TAG>.csv` | **public** bucket | One row per battle (34 columns, see [`docs/csv-batalhas.md`](docs/csv-batalhas.md) and the [contract](docs/contrato-csv.json)). |
| `jogador/<TAG>.json` | **public** bucket | `{"name": "…"}`, the player's own name. |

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
| Possibly lost battles | `monitoring.battle_gaps` |
| "Did not run" alert | Healthchecks.io |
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
  publish.py     CSV and JSON into the public bucket (incremental)
  pseudonym.py   HMAC of opponents
  repo.py        Postgres (watchlist, fetch_log, run_log, publish_log)
sql/             schema, monitoring and cost views
infra/ deploy/   provisioning and cron
docs/            CSV format, GCP changes, handover
tests/           pytest
```

### Where we are

- [x] Daily collection, bronze, control and monitoring
- [x] CSV and JSON publishing per player, opponents pseudonymized
- [x] ~57 players on the watchlist, the VM with no project role and no open SSH
- [ ] **Adaptive collection** and chained publishing ([#42](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/42), [#44](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/44))
- [ ] **Reconciliation** bronze → CSV, CSV contract and alerts ([#45](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/45), [#46](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/46), [#47](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/47))
- [ ] **New-tag request** from the page, with immediate collection ([#18](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/18))
- [ ] dbt warehouse (`data-royale-warehouse` repository, not created yet)

Conventions, decisions and the work log are in [`CLAUDE.md`](CLAUDE.md) and [`docs/retomada.md`](docs/retomada.md) (Portuguese). Code, comments and commits are in Portuguese; identifiers in English.

### Project repositories

| Repository | Role |
|---|---|
| **`clash-royale-ingestion`** (this one) | Collection, publishing, costs and monitoring |
| [`data-royale`](https://github.com/rocha-carvalhaes/data-royale) | The page |
| `data-royale-warehouse` | dbt warehouse (not created yet) |

---

## Português

```mermaid
flowchart LR
  API[API do jogo] -->|a cada ciclo| COL[Coleta<br/>VM e2-micro]
  COL -->|corpo bruto, gzip| B[(bronze<br/>GCS privado)]
  COL -->|controle e monitoramento| N[(Neon<br/>Postgres)]
  B --> PUB[Publicação]
  PUB -->|CSV e JSON por jogador| P[(bucket público)]
  P --> W[Página data-royale]
  N --> M[Painel de monitoramento]
```

### O que é
- A API só devolve as últimas **~30 batalhas** de cada jogador. Quem joga bastante perde o resto.
- Este repositório **coleta, guarda o dado bruto sem alterar** e **publica** um arquivo por jogador que a página lê.
- Roda numa VM gratuita do Google Cloud, com custo líquido de **R$ 0**.

### O que roda e quando

| Job | Faz | Quando hoje |
|---|---|---|
| **Coleta** (`main`) | Consulta o `battlelog` de cada jogador da watchlist e grava o corpo bruto no bronze | 1× por dia, 06:00 UTC |
| **Publicação** (`publish`) | Transforma o bronze em CSV, pseudonimiza, junta com o que já existe e grava no bucket público | 1× por dia, 06:10 UTC |
| **Monitoramento** | Views no Neon (`monitoring.*`) para o painel, mais Healthchecks.io para "não rodou" | contínuo |

> **Em mudança:** a coleta passa a ser **adaptativa** (de hora em hora para quem joga, a cada 15 min para quem joga muito, e cada vez mais espaçada para quem parou), para a página ficar sempre atual. Plano em [`data-royale#51`](https://github.com/rocha-carvalhaes/data-royale/issues/51).

### O que sai daqui

| Arquivo | Onde | Conteúdo |
|---|---|---|
| `bronze/clash_royale/battlelog/dt=…/hr=…/tag=…/<id>.json.gz` | bucket **privado** | Corpo bruto da API, exatamente como veio. Nunca é sobrescrito. |
| `jogador/<TAG>.csv` | bucket **público** | Uma linha por batalha (34 colunas, ver [`docs/csv-batalhas.md`](docs/csv-batalhas.md) e o [contrato](docs/contrato-csv.json)). |
| `jogador/<TAG>.json` | bucket **público** | `{"name": "…"}`, o nome do próprio jogador. |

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
| Batalhas possivelmente perdidas | `monitoring.battle_gaps` |
| Alerta de "não rodou" | Healthchecks.io |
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
  publish.py     CSV e JSON no bucket público (incremental)
  pseudonym.py   HMAC dos adversários
  repo.py        Postgres (watchlist, fetch_log, run_log, publish_log)
sql/             schema, views de monitoramento e de custo
infra/ deploy/   provisionamento e cron
docs/            formato do CSV, mudanças no GCP, retomada
tests/           pytest
```

### Onde estamos

- [x] Coleta diária, bronze, controle e monitoramento
- [x] Publicação de CSV e JSON por jogador, com adversários pseudonimizados
- [x] ~57 jogadores na watchlist, a VM sem papel no projeto e sem SSH aberto
- [ ] **Coleta adaptativa** e publicação encadeada ([#42](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/42), [#44](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/44))
- [ ] **Reconciliação** bronze → CSV, contrato do CSV e alertas ([#45](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/45), [#46](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/46), [#47](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/47))
- [ ] **Pedido de tag nova** pela página, com coleta na hora ([#18](https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues/18))
- [ ] Warehouse com dbt (repositório `data-royale-warehouse`, ainda não criado)

Convenções, decisões e o registro de trabalho estão no [`CLAUDE.md`](CLAUDE.md) e em [`docs/retomada.md`](docs/retomada.md). Código, comentários e commits em português; identificadores em inglês.

### Repositórios do projeto

| Repositório | Papel |
|---|---|
| **`clash-royale-ingestion`** (este) | Coleta, publicação, custos e monitoramento |
| [`data-royale`](https://github.com/rocha-carvalhaes/data-royale) | A página |
| `data-royale-warehouse` | Warehouse com dbt (ainda não criado) |

---

> This project is unofficial and is not endorsed by Supercell. See Supercell's Fan Content Policy: www.supercell.com/fan-content-policy.
