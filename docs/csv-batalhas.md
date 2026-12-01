# CSV de batalhas por jogador (issue #29)

Uma linha por batalha, do ponto de vista do jogador do arquivo (`jogador/<TAG>.csv`). Gerado por `battles.py` a partir do corpo bruto do `battlelog` (o bronze não é alterado). Campo ausente na API vira célula vazia.

**Status (2026-12-01):** conferido contra **uma amostra real do bronze**: 1 objeto, 30 batalhas de um jogador, todas do modo Ladder (`type = trail`, 1 contra 1). Os 30 `battle_id` saíram únicos, `startingTrophies`, `trophyChange` e `elixirLeaked` vieram em todas as batalhas, os baralhos têm 8 cartas e o resultado pelas coroas bate com o sinal da variação de troféus em todas. **Não conferido:** outros modos de jogo, 2 contra 2 e empates (nenhum na amostra). A amostra tem dados de jogadores e não foi para o repositório. Tamanho: 30 batalhas viram cerca de 17,6 KB de CSV (cerca de 590 bytes por batalha), contra 190 KB do JSON descomprimido.

Campo ausente na API vira célula vazia.

## Chave e deduplicação
`battle_id` = primeiros 16 caracteres do SHA-1 de `battleTime|<tags de todos os jogadores, ordenadas>`. É a mesma nos dois lados da batalha e em coletas diferentes. Ao juntar com o arquivo existente, a linha que já estava vence (idempotente) e o resultado sai ordenado por `battle_time`.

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
| `teammate_tag` | parceiro, em batalhas 2 contra 2 (vazio em 1 contra 1) |
| `opponent_count` | número de adversários na batalha |
| `opponent_tag`, `opponent_name` | **primeiro** adversário (em 2 contra 2 o segundo não aparece nas colunas) |
| `opponent_starting_trophies`, `opponent_trophy_change` | troféus do primeiro adversário |
| `deck_ids`, `deck_names`, `deck_levels`, `deck_evolution_levels` | cartas do jogador, **ordenadas pelo id da carta** e separadas por `;`, listas alinhadas. A evolução vem como a API informa (1 ou 2 nas cartas que têm; vazio nas demais); o significado de cada valor ainda não foi confirmado |
| `opponent_deck_ids`, `opponent_deck_names`, `opponent_deck_levels`, `opponent_deck_evolution_levels` | o mesmo para o primeiro adversário |

## Limites conhecidos
- Em 2 contra 2, só o primeiro adversário e o parceiro (por tag) entram na linha; o baralho do parceiro e do segundo adversário não.
- As cartas de apoio (tropas de torre), o clã, a raridade e o custo de elixir das cartas ainda não entram (o custo e a raridade ficam para o warehouse).
- Os nomes de carta vêm do idioma da API no momento da coleta.
