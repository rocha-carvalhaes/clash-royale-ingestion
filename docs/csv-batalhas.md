# CSV de batalhas por jogador (issue #29)

Uma linha por batalha, do ponto de vista do jogador do arquivo (`jogador/<TAG>.csv`). Gerado por `battles.py` a partir do corpo bruto do `battlelog` (o bronze não é alterado). Campo ausente na API vira célula vazia.

**Status:** as colunas seguem o formato público do `battlelog` e ainda **não foram conferidas contra um objeto real do bronze** (a sessão do agente não tem acesso ao GCS). Os testes usam amostras montadas à mão.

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
| `result` | `win`, `loss` ou `draw`, pela comparação das coroas; vazio se faltar o dado |
| `crowns`, `opponent_crowns` | coroas do jogador e do adversário |
| `starting_trophies`, `trophy_change` | troféus no começo da batalha e variação dela |
| `elixir_leaked`, `opponent_elixir_leaked` | elixir vazado de cada lado, quando a API informa |
| `teammate_tag` | parceiro, em batalhas 2 contra 2 (vazio em 1 contra 1) |
| `opponent_count` | número de adversários na batalha |
| `opponent_tag`, `opponent_name` | **primeiro** adversário (em 2 contra 2 o segundo não aparece nas colunas) |
| `opponent_starting_trophies`, `opponent_trophy_change` | troféus do primeiro adversário |
| `deck_ids`, `deck_names`, `deck_levels` | cartas do jogador, **ordenadas pelo id da carta** e separadas por `;`, listas alinhadas |
| `opponent_deck_ids`, `opponent_deck_names`, `opponent_deck_levels` | o mesmo para o primeiro adversário |

## Limites conhecidos
- Em 2 contra 2, só o primeiro adversário e o parceiro (por tag) entram na linha; o baralho do parceiro e do segundo adversário não.
- As cartas de apoio (tropas de torre) e as torres (vida) ainda não entram.
- Os nomes de carta vêm do idioma da API no momento da coleta.
