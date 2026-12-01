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
- **`battles.py`** (transformação do `battlelog` bruto em linhas de CSV, chave `battle_id`, junção idempotente) e `docs/csv-batalhas.md` foram escritos e conferidos com **uma amostra real de 30 batalhas de um jogador** (Ladder, 1 contra 1). **Verifique se estão na `main`:** ficaram na branch `ccr-c5f7d48f-s7pj7e` (commits `8c5b8d8` e `b19c2c4`), sem PR aberto no momento da escrita.
- A página (`data-royale`) já lê o CSV e mostra resumo, batalhas, vazamento de elixir e exportação; falta o bucket.

## O que fazer aqui (ordem)
1. **#29, o job:** listar os objetos do bronze por `tag=<TAG>`, transformar com `battles.py`, juntar pelo `battle_id` com o `jogador/<TAG>.csv` existente (incremental, idempotente) e gravar no **bucket público** (separado do bronze, com CORS e ciclo de vida); registrar sucesso e falha no `run_log`; testes com GCS simulado; rodar depois de cada coleta (ver a #13 sobre quando a VM está ligada); estimar o custo (≈ 590 bytes por batalha no CSV).
2. **Pseudonimização (decidida):** implementar no job conforme "Decisões do usuário".
3. **Conferir as colunas** com outros modos de jogo, 2 contra 2 e empates; confirmar o significado de `evolutionLevel` e do `null` em `princessTowersHitPoints`.
4. **#13 (VM liga e desliga) e #16 (watchlist aberta):** a API devolve só ~30 batalhas por coleta; coleta diária perde as do meio de quem joga mais que isso (`monitoring.battle_gaps` mede).
5. **#18 (pedido de entrada na watchlist):** endpoint que só enfileira (formato, limite, captcha); a validação de existência do jogador é feita aqui, do IP cadastrado na chave da API.
6. Depois do bucket: definir `VITE_DADOS_URL` como variável de Actions no `data-royale` (o `pages.yml` já a repassa) e conferir o site publicado.

## Cuidados
- **Nunca commitar amostras do bronze** (nomes e tags de jogadores), token, DSN ou URL de ping.
- Convenções do `CLAUDE.md` deste repositório (português; mudanças de schema aditivas; o bruto nunca é alterado) e o registro de trabalho em issues, com atualização do quadro.
