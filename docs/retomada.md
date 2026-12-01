# Retomada: ingestão e dados (2026-12-01)

Escrito ao fim de uma sessão na nuvem, sem acesso ao GCP, ao computador do usuário nem a configurações do GitHub. **O documento completo e a visão do projeto inteiro estão em `data-royale/docs/retomada.md`** (repositório da página); leia-o primeiro. Aqui, só o que é deste repositório. A fonte da verdade são as issues abertas.

## Estado
- A ingestão (cron, bronze no GCS, controle no Neon, monitoramento) está de pé.
- **`battles.py`** (transformação do `battlelog` bruto em linhas de CSV, chave `battle_id`, junção idempotente) e `docs/csv-batalhas.md` foram escritos e conferidos com **uma amostra real de 30 batalhas de um jogador** (Ladder, 1 contra 1). **Verifique se estão na `main`:** ficaram na branch `ccr-c5f7d48f-s7pj7e` (commits `8c5b8d8` e `b19c2c4`), sem PR aberto no momento da escrita.
- A página (`data-royale`) já lê o CSV e mostra resumo, batalhas, vazamento de elixir e exportação; falta o bucket.

## O que fazer aqui (ordem)
1. **#29, o job:** listar os objetos do bronze por `tag=<TAG>`, transformar com `battles.py`, juntar pelo `battle_id` com o `jogador/<TAG>.csv` existente (incremental, idempotente) e gravar no **bucket público** (separado do bronze, com CORS e ciclo de vida); registrar sucesso e falha no `run_log`; testes com GCS simulado; rodar depois de cada coleta (ver a #13 sobre quando a VM está ligada); estimar o custo (≈ 590 bytes por batalha no CSV).
2. **Decidir antes do bucket (usuário):** o CSV público inclui `opponent_tag` e `opponent_name`. Manter, pseudonimizar ou tirar (recomendação: pseudonimizar ou tirar).
3. **Conferir as colunas** com outros modos de jogo, 2 contra 2 e empates; confirmar o significado de `evolutionLevel` e do `null` em `princessTowersHitPoints`.
4. **#13 (VM liga e desliga) e #16 (watchlist aberta):** a API devolve só ~30 batalhas por coleta; coleta diária perde as do meio de quem joga mais que isso (`monitoring.battle_gaps` mede).
5. **#18 (pedido de entrada na watchlist):** endpoint que só enfileira (formato, limite, captcha); a validação de existência do jogador é feita aqui, do IP cadastrado na chave da API.
6. Depois do bucket: definir `VITE_DADOS_URL` como variável de Actions no `data-royale` (o `pages.yml` já a repassa) e conferir o site publicado.

## Cuidados
- **Nunca commitar amostras do bronze** (nomes e tags de jogadores), token, DSN ou URL de ping.
- Convenções do `CLAUDE.md` deste repositório (português; mudanças de schema aditivas; o bruto nunca é alterado) e o registro de trabalho em issues, com atualização do quadro.
