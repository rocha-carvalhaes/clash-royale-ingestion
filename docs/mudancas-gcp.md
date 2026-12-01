# Registro de mudanças no GCP e na VM

Para investigar comportamento inesperado: o que mudou, quando (UTC), como conferir e como desfazer. Projeto `clash-royale-ingestion` (número `693997234864`). Acrescente uma seção por data; não apague as antigas.

## 2026-12-01

| Hora (UTC) | Mudança | Origem |
|---|---|---|
| 15:23 | Bucket `data-royale-public` criado, com leitura pública sem listagem e CORS | `infra/publicar_bucket.sh` (#29) |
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

### Agente de serviço do BigQuery Data Transfer
- Conta: `service-693997234864@gcp-sa-bigquerydatatransfer.iam.gserviceaccount.com`, administrada pelo Google.
- Adicionada em `2026-12-01T16:28:07Z` por `service-agent-manager@system.gserviceaccount.com`.
- Causa provável (pela coincidência de horário; o log não cita o comando): `bq ls --transfer_config`, rodado para listar transferências agendadas. A consulta não listou nenhuma. A API já estava ativada.
- Decisão do usuário: **manter**.
- Para remover: `gcloud projects remove-iam-policy-binding clash-royale-ingestion --member=serviceAccount:service-693997234864@gcp-sa-bigquerydatatransfer.iam.gserviceaccount.com --role=roles/bigquerydatatransfer.serviceAgent`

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

O log de auditoria de atividade administrativa é guardado pelo Google por prazo limitado (400 dias, pelo padrão documentado). Depois disso, este arquivo é o registro.
