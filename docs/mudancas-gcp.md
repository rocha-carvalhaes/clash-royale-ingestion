# Registro de mudanças no GCP e na VM

Para investigar comportamento inesperado: o que mudou, quando (UTC), como conferir e como desfazer. Projeto `clash-royale-ingestion` (número `693997234864`). Acrescente uma seção por data; não apague as antigas.

## 2026-12-01

| Hora (UTC) | Mudança | Origem |
|---|---|---|
| 15:23 | Bucket `data-royale-public` criado, com leitura pública sem listagem e CORS | `infra/publicar_bucket.sh` (#29) |
| 2026-12-03 18:30 | Bucket **privado** `data-royale-requests` criado (us-central1, acesso uniforme, prevenção de acesso público); ciclo de vida: apaga `limites/` com mais de 1 dia e `pedidos/` com mais de 30 | autorizado pelo usuário; fila do cadastro de tag (#18), ainda sem contas de serviço nem permissões |
| 2026-12-03 18:45 a 18:50 | APIs Cloud Run, Cloud Build e Artifact Registry; contas `data-royale-pedidos` e `data-royale-build`; segredos `origin-salt` e `turnstile-secret`; repositório de imagens `data-royale`; serviço Cloud Run `data-royale-pedidos` (máx. 2 instâncias, público); `objectAdmin` da conta da VM em `data-royale-requests` | autorizados pelo usuário; endpoint do cadastro de tag (#18) |
| 15:23 | API `secretmanager.googleapis.com` ativada; segredo `pseudonym-secret` (versão 1) criado | #29 |
| antes de 16:12 | VM: código em `143546a`, variáveis `PUBLIC_BUCKET` e `PSEUDONYM_SECRET` no `.env`, linha de publicação no cron, `/var/log/clash-royale-publish.log` | #29 |
| 16:28 | Papel `roles/bigquerydatatransfer.serviceAgent` adicionado ao projeto (ver abaixo) | efeito colateral |
| 16:48 | API `billingbudgets.googleapis.com` ativada; orçamento de R$ 5 por mês, avisos em 50 %, 90 % e 100 % | #29 |
| 17:53 | VM: código atualizado para `ae56bed`; coleta e publicação executadas à mão | #33 |
| 17:54 | `objectCreator` e `objectViewer` no bronze e `objectUser` no público para `693997234864-compute@developer.gserviceaccount.com` | #32 |
| 17:57 | **`roles/editor` removido** dessa conta | #32 |
| 18:07 e 18:09 | Coleta e publicação por cron temporário, com sucesso; agendamento removido | #32 |
| depois de 18:09 | Objeto de teste `_teste/permissao.txt` criado pela VM e apagado do bronze (a exclusão reversível o mantém por 7 dias) | #32 |
| depois de 18:17 | VM: apagados `.env.bak-20261201` e `crontab.bak-20261201`; antes, conferido que não tinham variável nem agendamento ausente na configuração atual | pedido do usuário |

Os horários de IAM, APIs, bucket e segredo vêm do log de auditoria; os da VM, da sessão que fez as mudanças. A tabela cobre o que foi feito pelas sessões de trabalho, não é uma auditoria completa do projeto.
| cerca de 23:58 | **Firewall:** criada `allow-ssh-iap` (tcp:22 só de `35.235.240.0/20`, faixa do túnel IAP); removidas `default-allow-ssh` e `default-allow-rdp` (abertas para `0.0.0.0/0`). Acesso testado pelo túnel antes e depois; sem túnel, a porta 22 expira | #40 |

### Agente de serviço do BigQuery Data Transfer
- Conta: `service-693997234864@gcp-sa-bigquerydatatransfer.iam.gserviceaccount.com`, administrada pelo Google.
- Adicionada em `2026-12-01T16:28:07Z` por `service-agent-manager@system.gserviceaccount.com`.
- Causa provável (pela coincidência de horário; o log não cita o comando): `bq ls --transfer_config`, rodado para listar transferências agendadas. A consulta não listou nenhuma. A API já estava ativada.
- Decisão do usuário: **manter**.
- Para remover: `gcloud projects remove-iam-policy-binding clash-royale-ingestion --member=serviceAccount:service-693997234864@gcp-sa-bigquerydatatransfer.iam.gserviceaccount.com --role=roles/bigquerydatatransfer.serviceAgent`

## 2026-12-17 (disjuntor #63, semeadura de adversários #65, faixa pesado em 1 h #67)

| Hora (UTC) | Mudança | Origem |
|---|---|---|
| ~03:15 | **Neon:** `sql/schema.sql` aplicado (colunas `publicar`, `origem`, `semear_adversarios`, `ultimo_confronto`, `motivo_saida` em `players_watchlist`); os 66 jogadores existentes ficaram com `publicar = true`. `sql/monitoring.sql` reaplicado | #65 |
| ~03:18 | **VM:** `git pull` de `0bc050c` para `c29821f` (sem `pip install`: instalação editável de `src/`, sem dependência nova) | #63, #65, #67 |
| ~03:19 | **Cron:** backup em `~/crontab.antes-2026-12-17.txt`; a linha `*/15` da coleta passa a usar `flock -n /tmp/clash-coleta.lock` | #65 |
| ~03:19 | **`.env` da VM:** `API_OUTAGE_THRESHOLD=5`, `RUN_SLOW_SECONDS=720`, `TETO_ADVERSARIOS=1000`, `SEED_OPPONENTS=off` | #63, #65 |
| 03:24 | **Semeadura inicial** (`semear_adversarios --origem <origem> --gravar`): 235 adversários inseridos com `publicar = false`; a origem foi marcada com `semear_adversarios = true` | #65 |
| 04:07 | **`.env` da VM:** `SEED_OPPONENTS=on` (semeadura contínua ligada, depois da rodada das 04:00 conferida: 289 jogadores, 0 falhas, 113 s; bucket público sem objetos de adversários) | #65 |

**Como investigar:** `SELECT publicar, is_active, count(*) FROM players_watchlist GROUP BY 1, 2;` (esperado: 66 públicos e os adversários privados); duração das rodadas em `run_log`; `gcloud storage ls gs://data-royale-public/jogador/ | wc -l` não pode crescer com a semeadura; `docs/investigar-falhas.md`.

**Como desfazer:**
- Código: na VM, `git checkout 0bc050c` (as colunas novas são aditivas e não atrapalham o código antigo).
- Cron: `crontab ~/crontab.antes-2026-12-17.txt`.
- Semeadura: `UPDATE players_watchlist SET is_active = false, motivo_saida = 'remocao' WHERE NOT publicar AND origem LIKE 'adversario:%';` (para apagar de vez: `DELETE` na mesma condição; o histórico no bronze permanece) e `UPDATE players_watchlist SET semear_adversarios = false;`.
- Semeadura contínua: `SEED_OPPONENTS=off` no `.env` (ligado às 04:07).

## Se algo falhar
**Sinais de falta de permissão:** erro 403 no log; `storage_error` em `fetch_log`; status diferente de `success` em `run_log` ou `publish_log`. O que usa a conta da VM só tem acesso aos dois buckets, então um recurso novo do GCP usado por ela falha até receber permissão própria.

```bash
# logs na VM
tail -n 50 /var/log/clash-royale-ingestion.log /var/log/clash-royale-publish.log
# mudanças de permissão no projeto
gcloud logging read 'protoPayload.methodName="SetIamPolicy" AND resource.type="project"' --project=clash-royale-ingestion --freshness=400d
# permissões atuais
gcloud projects get-iam-policy clash-royale-ingestion
gcloud storage buckets get-iam-policy gs://clash-royale-raw-battlelog
gcloud storage buckets get-iam-policy gs://data-royale-public
```

**Desfazer a remoção do Editor** (para isolar a causa; depois, conceder só o que faltava e remover de novo):

```bash
gcloud projects add-iam-policy-binding clash-royale-ingestion \
  --member=serviceAccount:693997234864-compute@developer.gserviceaccount.com --role=roles/editor
```

**Acesso à VM (desde #40):** só pelo túnel IAP: `gcloud compute ssh clash-royale-ingestion-vm --zone us-central1-a --tunnel-through-iap`. Se o túnel falhar, confira a regra `allow-ssh-iap`. Para desfazer o fechamento (reabrir SSH para a internet, só em emergência):

```bash
gcloud compute firewall-rules create default-allow-ssh --network default --allow tcp:22 --source-ranges 0.0.0.0/0 --project clash-royale-ingestion
```

A regra `default-allow-rdp` (tcp:3389) não foi recriada de propósito: a VM é Linux. O cron e o Healthchecks não dependem da porta 22.

O log de auditoria de atividade administrativa é guardado pelo Google por prazo limitado (400 dias, pelo padrão documentado). Depois disso, este arquivo é o registro.
