# Primeira rodada pelo Cloud Shell (sem o computador)

**Já executado em 2026-12-01** (pelo computador): o bucket `data-royale-public` e o segredo `pseudonym-secret` existem, a página aponta para o bucket e o job está no cron da VM. **Não recrie o segredo.** O guia fica como referência para refazer o ambiente.

Serve para criar o bucket público e gerar os primeiros CSV a partir do celular. O dia a dia **não** passa por aqui: depois, o job roda na VM depois de cada coleta (ver o fim deste arquivo).

Abra https://console.cloud.google.com no navegador do celular (modo "versão para computador" ajuda), escolha o projeto e toque em **Ativar o Cloud Shell** (ícone `>_`). Cole os blocos abaixo, um de cada vez.

## 1. Código
```bash
git clone https://github.com/rocha-carvalhaes/clash-royale-ingestion.git && cd clash-royale-ingestion
```

## 2. Bucket público (em outro ambiente, troque o nome: ele precisa ser único no mundo)
```bash
bash infra/publicar_bucket.sh clash-royale-ingestion data-royale-public https://rocha-carvalhaes.github.io us-central1
```
No fim ele mostra três conferências: leitura pública **200**, listagem pública **401 ou 403** e CORS presente. Se a leitura der 403, uma política da organização pode bloquear bucket público.

## 3. Segredo da pseudonimização (só se ele ainda não existir)
```bash
gcloud secrets create pseudonym-secret --replication-policy=automatic --project clash-royale-ingestion
openssl rand -hex 32 | gcloud secrets versions add pseudonym-secret --data-file=- --project clash-royale-ingestion
```
**Esse segredo não pode ser perdido nem trocado**: se mudar, os identificadores novos deixam de bater com os antigos. A API de Secret Manager pode pedir para ser ativada; aceite.

## 4. Instalar e testar sem gravar
```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -q -e .
export GCS_BUCKET=clash-royale-raw-battlelog PUBLIC_BUCKET=data-royale-public
export PSEUDONYM_SECRET=$(gcloud secrets versions access latest --secret=pseudonym-secret --project clash-royale-ingestion)
python -m clash_royale_ingestion.publish --tags SUATAG --dry-run
```
Troque `SUATAG` pela tag de um jogador da watchlist, sem `#`. A simulação mostra quantas linhas geraria e não grava nada.

## 5. Rodar de verdade e conferir
```bash
python -m clash_royale_ingestion.publish --tags SUATAG
curl -s https://storage.googleapis.com/data-royale-public/jogador/SUATAG.csv | head -3
```
Confira que **não há nome nem tag de adversário** (só `opponent_id`, um código). Para todos os jogadores da watchlist, rode com `--tags TAG1,TAG2,...`.

## 6. Ligar a página
No GitHub, repositório `data-royale`: Settings → Secrets and variables → Actions → **Variables** → nova variável `VITE_DADOS_URL` = `https://storage.googleapis.com/data-royale-public`. Depois faça um push na `main` (ou rode o workflow "Publicar no GitHub Pages" manualmente) e abra a página com `?jogador=SUATAG`.

## 7. No dia a dia (na VM)
1. Aplique a tabela do log no Neon (editor SQL do console, o trecho `publish_log` do fim de `sql/schema.sql`).
2. No `.env` da VM, acrescente `PUBLIC_BUCKET=...` e `PSEUDONYM_SECRET=...` (o valor do segredo acima).
3. A conta de serviço da VM precisa de `roles/storage.objectUser` no bucket público (o script mostra o comando) e de `roles/storage.objectCreator` e `roles/storage.objectViewer` no bronze (`infra/provision.sh`). Ela **não** tem papel no projeto.
4. Atualize o cron com a segunda linha de `deploy/crontab.example` (o job roda depois da coleta).
5. Crie o **alerta de orçamento** no Console (Faturamento → Orçamentos e alertas).
