# CSV de batalhas por jogador (issue #29)

> **Público e pseudonimizado (decisão de 2026-12-01).** O arquivo fica num bucket público: **não traz nome de nenhum adversário**, e as tags de adversário e de parceiro saem como `opponent_id` e `teammate_id`, identificadores estáveis por HMAC com um segredo que só a ingestão conhece (`pseudonym.py`). O `battle_id` também deriva do segredo. A tag do próprio jogador continua só no nome do arquivo.

Uma linha por batalha, do ponto de vista do jogador do arquivo (`jogador/<TAG>.csv`). Gerado por `battles.py` a partir do corpo bruto do `battlelog` (o bronze não é alterado). Campo ausente na API vira célula vazia.

**Status (2026-12-01):** conferido contra **uma amostra real do bronze**: 1 objeto, 30 batalhas de um jogador, todas do modo Ladder (`type = trail`, 1 contra 1). Os 30 `battle_id` saíram únicos, `startingTrophies`, `trophyChange` e `elixirLeaked` vieram em todas as batalhas, os baralhos têm 8 cartas e o resultado pelas coroas bate com o sinal da variação de troféus em todas. **Não conferido:** outros modos de jogo, 2 contra 2 e empates (nenhum na amostra). A amostra tem dados de jogadores e não foi para o repositório. Tamanho: 30 batalhas viram cerca de 17,6 KB de CSV (cerca de 590 bytes por batalha), contra 190 KB do JSON descomprimido.

Campo ausente na API vira célula vazia.

## Chave e deduplicação
`battle_id` = 16 caracteres hexadecimais do HMAC-SHA256 (com o segredo) de `batalha|battleTime|<tags de todos os jogadores, ordenadas>`. É a mesma nos dois lados da batalha e em coletas diferentes. Ao juntar com o arquivo existente, a linha que já estava vence (idempotente) e o resultado sai ordenado por `battle_time`.

## Contrato (issue #46)
As **34 colunas**, a ordem, os tipos e o que a página precisa estão em [`contrato-csv.json`](contrato-csv.json), que é a **fonte única**: `tests/test_contrato.py` reprova se o produtor escrever outra coisa (nome, ordem ou tipo). Regra de mudança: coluna nova **no fim** não muda a versão; remover, renomear, reordenar ou mudar o tipo exige versão nova e aviso prévio ao `data-royale`, que trata coluna **obrigatória** ausente (`battle_time` e `result`) como "o formato dos dados mudou" e as **opcionais** ausentes como dado não informado. O consumidor mantém uma cópia do arquivo (`data-royale/src/dados/contrato-csv.json`); ao mudar o contrato aqui, copie para lá.

## Colunas
| Coluna | Descrição |
|---|---|
| `battle_id` | chave única da batalha |
| `battle_time` | início da batalha, UTC, `YYYY-MM-DDTHH:MM:SSZ` |
| `type` | tipo da batalha na API (por exemplo, `pathOfLegend`, `PvP`) |
| `game_mode_id`, `game_mode_name` | modo de jogo |
| `arena_id`, `arena_name` | arena |
| `is_ladder_tournament` | `true` ou `false` |
| `deck_selection` | como o baralho foi escolhido (por exemplo, `collection`) |
| `league_number` | número da liga informado pela API |
| `result` | `win`, `loss` ou `draw`, pela comparação das coroas; vazio se faltar o dado |
| `crowns`, `opponent_crowns` | coroas do jogador e do adversário |
| `starting_trophies`, `trophy_change` | troféus no começo da batalha e variação dela |
| `elixir_leaked`, `opponent_elixir_leaked` | elixir vazado de cada lado, quando a API informa |
| `king_tower_hp`, `princess_towers_hp` | vida das torres no fim da batalha, do jogador; nas princesas, lista separada por `;` (vazia quando a API manda `null`, o significado exato disso ainda não foi confirmado) |
| `opponent_king_tower_hp`, `opponent_princess_towers_hp` | o mesmo para o primeiro adversário |
| `teammate_id` | parceiro (identificador pseudonimizado), em batalhas 2 contra 2; vazio em 1 contra 1 |
| `opponent_count` | número de adversários na batalha |
| `opponent_id` | **primeiro** adversário, como identificador pseudonimizado (em 2 contra 2 o segundo não aparece nas colunas). **Não há nome.** |
| `opponent_starting_trophies`, `opponent_trophy_change` | troféus do primeiro adversário |
| `deck_ids`, `deck_names`, `deck_levels`, `deck_evolution_levels` | cartas do jogador, **ordenadas pelo id da carta** e separadas por `;`, listas alinhadas. A evolução vem como a API informa (1 ou 2 nas cartas que têm; vazio nas demais); o significado de cada valor ainda não foi confirmado |
| `opponent_deck_ids`, `opponent_deck_names`, `opponent_deck_levels`, `opponent_deck_evolution_levels` | o mesmo para o primeiro adversário |

## Como o arquivo é publicado
`python -m clash_royale_ingestion.publish` (`publish.py`) lê os objetos do bronze de cada jogador, transforma, junta pelo `battle_id` com o `jogador/<TAG>.csv` que já existe e grava no bucket público com `Cache-Control: public, max-age=300`. É incremental: o objeto publicado guarda no metadado `processed_until` a hora do último objeto do bronze processado, e a rodada seguinte relê só do que veio dali em diante (a hora da marca entra de novo, por segurança). Quem ainda não tem batalhas não ganha CSV: a marca fica num objeto vazio `estado/<TAG>`, que a página não lê. O histórico já publicado nunca se perde, mesmo que o bronze mude. Além do CSV, publica `jogador/<TAG>.json` com o nome do próprio jogador e **de quando são os dados** (issue #44); quem não tem batalhas não tem o arquivo. O nome fica fora do CSV, que não muda de formato.

```json
{"name": "…", "collected_at": "2026-12-02T20:00:05Z", "last_battle_at": "2026-12-02T19:30:00Z", "battles": 71, "gap_suspected": false}
```

| Campo | Significado |
|---|---|
| `name` | nome do próprio jogador, da batalha mais recente do bronze |
| `collected_at` | **última consulta bem-sucedida** à API (UTC, em segundos): a página mostra "atualizado em" com ele |
| `last_battle_at` | batalha mais recente que já vimos (pode ser `null`) |
| `battles` | quantas batalhas há no CSV publicado |
| `gap_suspected` | a última consulta suspeitou de lacuna (log cheio e todas as batalhas novas): pode haver batalhas que a coleta não alcançou |

O arquivo é regravado quando o conteúdo muda, ou seja, **a cada consulta** (cerca de 1 por hora por jogador ativo), com `Cache-Control: public, max-age=300`. **A página precisa tolerar os campos ausentes:** arquivos antigos só têm `name`, e os campos de atualidade passam a existir depois da primeira consulta com o código novo. A rodada diária completa (`publish`) lê os campos do Neon (`players_watchlist` e o último `fetch_log`); com `PUBLISH_AFTER_COLLECT` ligado, a própria coleta publica logo depois de consultar, só dos jogadores consultados: quem trouxe batalha nova passa pelo CSV e pelo JSON, e quem não trouxe só tem o JSON atualizado (sem ler o CSV nem o bronze). Roda na VM depois de cada coleta e deixa uma linha em `publish_log`. Primeira rodada e criação do bucket: `deploy/primeira-rodada-cloudshell.md`.

## Limites conhecidos
- Em 2 contra 2, só o primeiro adversário e o parceiro (por tag) entram na linha; o baralho do parceiro e do segundo adversário não.
- As cartas de apoio (tropas de torre), o clã, a raridade e o custo de elixir das cartas ainda não entram (o custo e a raridade ficam para o warehouse).
- Os nomes de carta vêm do idioma da API no momento da coleta.
