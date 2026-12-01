# Retomada: ingestão e dados (2026-12-01)

Escrito ao fim de uma sessão na nuvem, sem acesso ao GCP, ao computador do usuário nem a configurações do GitHub. **O documento completo e a visão do projeto inteiro estão em `data-royale/docs/retomada.md`** (repositório da página); leia-o primeiro. Aqui, só o que é deste repositório. A fonte da verdade são as issues abertas.

## Decisões do usuário (2026-12-01)
- **Bucket público do Google (opção A)** para os CSV por jogador; **sem servidor intermediário**. O servidor que o usuário já tem para outro app **está fora do projeto**.
- Proteções do bucket: leitura pública **sem listagem** (permissão de baixar pelo nome, sem listar; confirmar o papel exato do Google ao criar), `Cache-Control` curto nos arquivos, **alerta de orçamento** no Google Cloud e CORS só para o domínio da página. Se o tráfego ou o custo incomodar, o próximo passo é um CDN na frente (a página só troca o `VITE_DADOS_URL`).
- **Pseudonimizar os adversários no CSV público:** `opponent_name` sai; `opponent_tag` e `teammate_tag` viram um identificador estável por HMAC com um segredo guardado só no ambiente da ingestão (hash simples seria reversível). A tag do próprio jogador continua no nome do arquivo. O segredo precisa ser mantido (se mudar, os identificadores novos deixam de bater com os antigos).
- O **job roda na VM depois de cada coleta** (não é manual); o Cloud Shell serve só para a primeira rodada e para criar o bucket. O usuário ainda não tem acesso ao computador, mas tem o app do Google Cloud e o Neon no celular.
- O endpoint de **cadastro de tags (#18, #12)** continua sendo uma função serverless que só enfileira, não o servidor existente.

## Estado
- A ingestão (cron, bronze no GCS, controle no Neon, monitoramento) está de pé.
- **`battles.py`** (transformação do `battlelog` bruto em linhas de CSV, chave `battle_id`, junção idempotente) e `docs/csv-batalhas.md` foram escritos e conferidos com **uma amostra real de 30 batalhas de um jogador** (Ladder, 1 contra 1). Estão na `main` (PR #30).
- O job **`publish.py`**, a pseudonimização (`pseudonym.py`), o script do bucket e o guia da primeira rodada estão na `main` (PR #31), com 44 testes. Falta rodar tudo contra o bronze real.
- A página (`data-royale`) já lê o CSV (sem `opponent_name`, PR #25 mesclado) e mostra resumo, batalhas, vazamento de elixir e exportação; falta o bucket.

## O que fazer aqui (ordem)
1. **#29, o job está escrito (`publish.py`, 10 testes com GCS simulado) mas ainda não rodou contra o bronze real.** Falta: criar o bucket público e rodar a primeira rodada (**passo a passo em `deploy/primeira-rodada-cloudshell.md`**, que serve para o Cloud Shell e, com `gcloud auth login` e `gcloud auth application-default login`, para o computador); conferir a saída real (sem nome nem tag de adversário no CSV publicado, `processed_until` nos metadados); ligar à VM (variáveis `PUBLIC_BUCKET` e `PSEUDONYM_SECRET`, permissão `objectAdmin` da conta da VM no bucket público, tabela `publish_log` aplicada no Neon, segunda linha do `deploy/crontab.example`); estimar o custo e criar o alerta de orçamento.
2. **Pseudonimização (feita no código, `pseudonym.py`):** guardar o segredo no Secret Manager e **nunca trocá-lo**. A página já deixou de ler `opponent_name` (PR #25 mesclado), então pode publicar o bucket.
3. **Conferir as colunas** com outros modos de jogo, 2 contra 2 e empates; confirmar o significado de `evolutionLevel` e do `null` em `princessTowersHitPoints`.
4. **#13 (VM liga e desliga) e #16 (watchlist aberta):** a API devolve só ~30 batalhas por coleta; coleta diária perde as do meio de quem joga mais que isso (`monitoring.battle_gaps` mede).
5. **#18 (pedido de entrada na watchlist):** endpoint que só enfileira (formato, limite, captcha); a validação de existência do jogador é feita aqui, do IP cadastrado na chave da API.
6. Depois do bucket: definir `VITE_DADOS_URL` como variável de Actions no `data-royale` (o `pages.yml` já a repassa) e conferir o site publicado.

## Cuidados
- **Nunca commitar amostras do bronze** (nomes e tags de jogadores), token, DSN ou URL de ping.
- Convenções do `CLAUDE.md` deste repositório (português; mudanças de schema aditivas; o bruto nunca é alterado) e o registro de trabalho em issues, com atualização do quadro.
