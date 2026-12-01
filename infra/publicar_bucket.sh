#!/usr/bin/env bash
# Cria (ou confere) o bucket PÚBLICO dos CSV por jogador (issue #29). Pode rodar de novo sem problema.
#
# Uso:  bash infra/publicar_bucket.sh <projeto> <bucket> <origem-da-pagina> [regiao]
# Ex.:  bash infra/publicar_bucket.sh clash-royale-ingestion data-royale-dados https://rocha-carvalhaes.github.io southamerica-east1
#
# O que faz:
#   1. cria o bucket com acesso uniforme (sem ACL por objeto);
#   2. deixa QUALQUER PESSOA ler um objeto pelo nome (papel legacyObjectReader), SEM poder listar o bucket;
#   3. libera CORS só para a origem da página;
#   4. confere: um objeto de teste é lido sem login e a listagem pública é negada.
# Não mexe no bucket do bronze, que continua privado.
set -euo pipefail

PROJETO=${1:?informe o projeto}
BUCKET=${2:?informe o nome do bucket (único no mundo)}
ORIGEM=${3:?informe a origem da página, por exemplo https://conta.github.io}
REGIAO=${4:-southamerica-east1}

if ! gcloud storage buckets describe "gs://${BUCKET}" --project "${PROJETO}" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${BUCKET}" --project "${PROJETO}" --location "${REGIAO}" \
    --uniform-bucket-level-access --default-storage-class=STANDARD
else
  echo "o bucket gs://${BUCKET} já existe; só confiro a configuração"
fi

# Ler pelo nome, sem listar: legacyObjectReader dá storage.objects.get e não dá storage.objects.list.
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" --member=allUsers \
  --role=roles/storage.legacyObjectReader >/dev/null

CORS=$(mktemp)
cat > "${CORS}" <<JSON
[{"origin": ["${ORIGEM}"], "method": ["GET", "HEAD"], "responseHeader": ["Content-Type"], "maxAgeSeconds": 3600}]
JSON
gcloud storage buckets update "gs://${BUCKET}" --cors-file="${CORS}" >/dev/null
rm -f "${CORS}"

# Conferência: objeto de teste lido sem login, listagem pública negada, CORS presente.
TESTE=$(mktemp)
echo "teste" > "${TESTE}"
gcloud storage cp "${TESTE}" "gs://${BUCKET}/_teste.txt" >/dev/null
rm -f "${TESTE}"
LEITURA=$(curl -s -o /dev/null -w '%{http_code}' "https://storage.googleapis.com/${BUCKET}/_teste.txt")
LISTA=$(curl -s -o /dev/null -w '%{http_code}' "https://storage.googleapis.com/storage/v1/b/${BUCKET}/o")
CABECALHO=$(curl -s -D - -o /dev/null -H "Origin: ${ORIGEM}" "https://storage.googleapis.com/${BUCKET}/_teste.txt" | tr -d '\r' | grep -i '^access-control-allow-origin' || true)
gcloud storage rm "gs://${BUCKET}/_teste.txt" >/dev/null

echo "leitura pública do objeto: HTTP ${LEITURA} (esperado 200)"
echo "listagem pública do bucket: HTTP ${LISTA} (esperado 401 ou 403)"
echo "CORS: ${CABECALHO:-AUSENTE}"
if [[ "${LEITURA}" != "200" || ( "${LISTA}" != "401" && "${LISTA}" != "403" ) || -z "${CABECALHO}" ]]; then
  echo "ATENÇÃO: alguma conferência falhou. Se a leitura deu 403, uma política da organização pode impedir bucket público." >&2
  exit 1
fi

cat <<FIM

Bucket público pronto. Endereço dos arquivos: https://storage.googleapis.com/${BUCKET}/jogador/<TAG>.csv
Para a página: defina a variável de Actions VITE_DADOS_URL = https://storage.googleapis.com/${BUCKET}

Falta (não é feito por este script):
  - a conta de serviço da VM precisa gravar neste bucket:
      gcloud storage buckets add-iam-policy-binding gs://${BUCKET} --member=serviceAccount:<conta-da-vm> --role=roles/storage.objectAdmin
  - alerta de orçamento (Console > Faturamento > Orçamentos e alertas): um valor baixo, com alertas em 50 % e 100 %.
FIM
