# Endpoint do cadastro de tag (Cloud Run)

Código em `src/clash_royale_ingestion/endpoint.py`, imagem em `endpoint/Dockerfile`. **No ar desde 2026-12-03** (issue #18): serviço `data-royale-pedidos` no Cloud Run (us-central1, máximo de 2 instâncias).
Só valida e enfileira; **não fala com o Neon nem com a API do jogo**. A VM lê a fila (`pedidos.py`).

## Contrato
`POST /pedidos` com `{"tag": "2Q0YUJ09R", "token": "<token do Turnstile>"}`. Respostas: `202` recebido, `400` malformado ou tag inválida,
`403` captcha reprovado, `429` mais de 5 pedidos novos na hora pela mesma origem, `503` capacidade cheia (do próprio Cloud Run).
Repetir uma tag já pedida ou já coletada responde `202` sem gastar limite nem captcha. CORS só para `https://rocha-carvalhaes.github.io`.

## O que foi criado (2026-12-03, autorizado pelo usuário; os comandos abaixo servem de receita)
Bucket `data-royale-requests`; contas `data-royale-pedidos` (objectCreator e objectViewer só nesse bucket) e `data-royale-build` (lê `<projeto>_cloudbuild`, grava no repositório de imagens `data-royale`, escreve log); segredos `origin-salt` e `turnstile-secret`; a VM (conta padrão do Compute) com `objectAdmin` só em `data-royale-requests`. Imagem: `gcloud builds submit --config endpoint/cloudbuild.yaml --substitutions _IMAGEM=<imagem> --service-account projects/<projeto>/serviceAccounts/data-royale-build@<projeto>.iam.gserviceaccount.com .`
1. **Site do Turnstile** na Cloudflare (domínio `rocha-carvalhaes.github.io`): a chave **pública** vai para a página (`VITE_TURNSTILE_CHAVE`); a **secreta**, para o Secret Manager.
2. **Bucket privado** (por exemplo `data-royale-requests`, mesma região do bronze), acesso uniforme, **sem acesso público**, com regra de ciclo de vida que apaga `limites/` com mais de 1 dia.
3. **Contas de serviço** com o mínimo: a do endpoint com `roles/storage.objectCreator` e `roles/storage.objectViewer` no bucket de pedidos e `objectViewer` no público; a da VM com `roles/storage.objectAdmin` no bucket de pedidos e escrita no público.
4. **Segredos** (Secret Manager): `TURNSTILE_SECRET` e `ORIGIN_SALT` (aleatório, nunca mudar sem aviso: zera os contadores).
5. **Deploy**, com o teto de custo:
   ```
   gcloud run deploy data-royale-pedidos --source . --dockerfile endpoint/Dockerfile --region us-central1 \
     --allow-unauthenticated --min-instances 0 --max-instances 2 --concurrency 20 --cpu 1 --memory 256Mi \
     --service-account <conta do endpoint> \
     --set-env-vars REQUESTS_BUCKET=<bucket>,PUBLIC_BUCKET=data-royale-public,LIMITE_POR_HORA=5 \
     --set-secrets TURNSTILE_SECRET=<segredo>:latest,ORIGIN_SALT=<segredo>:latest
   ```
   (`--source` com Dockerfile em subpasta pode exigir `gcloud builds submit`; confirmar na hora.)
6. **Alerta de orçamento** do projeto (só avisa; cortar custo automático seria outra decisão).
7. Na página: variáveis de Actions `VITE_CADASTRO_URL` (endereço do serviço, sem barra no fim) e `VITE_TURNSTILE_CHAVE`.
8. Na VM: `REQUESTS_BUCKET`, cron `pedidos` (ver `deploy/crontab.example`) e, opcional, `HEALTHCHECK_REQUESTS_URL`.

## Privacidade
O IP vira um HMAC com sal secreto e **não é gravado**; o arquivo da fila tem só a tag e a hora. O status público tem só a tag e o estado.
