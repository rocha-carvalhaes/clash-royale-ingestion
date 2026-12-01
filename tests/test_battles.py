import json

from clash_royale_ingestion.battles import (
    COLUMNS, battle_id, from_csv, merge_rows, row_from_battle, rows_from_body, to_csv,
)


def _cards(ids):
    # o campo evolutionLevel só existe nas cartas que têm evolução (amostra real do bronze)
    return [{"id": i, "name": f"carta{i}", "level": 14, **({"evolutionLevel": 1} if i == 10 else {})} for i in ids]


def _batalha(tempo="20261128T120000.000Z", eu="#P0Y", adv="#L2C", coroas=(2, 1), parceiro=None):
    team = [{"tag": eu, "name": "eu", "crowns": coroas[0], "startingTrophies": 5000,
             "trophyChange": 30, "elixirLeaked": 1.5, "kingTowerHitPoints": 7728,
             "princessTowersHitPoints": [1956, 4231], "cards": _cards([30, 10, 20, 40, 50, 60, 70, 80])}]
    if parceiro:
        team.append({"tag": parceiro, "name": "par", "crowns": coroas[0], "cards": _cards([1])})
    return {"type": "pathOfLegend", "battleTime": tempo, "isLadderTournament": False,
            "arena": {"id": 54000000, "name": "Arena"}, "gameMode": {"id": 72000006, "name": "Ladder"},
            "deckSelection": "collection", "team": team,
            "opponent": [{"tag": adv, "name": "adv", "crowns": coroas[1], "startingTrophies": 4900,
                          "trophyChange": -30, "princessTowersHitPoints": None,
                          "cards": _cards([2, 1])}], "leagueNumber": 1}


def test_linha_basica():
    r = row_from_battle(_batalha(), "p0y")
    assert r["battle_time"] == "2026-11-28T12:00:00Z"
    assert r["result"] == "win" and r["crowns"] == "2" and r["opponent_crowns"] == "1"
    assert r["starting_trophies"] == "5000" and r["trophy_change"] == "30"
    assert r["elixir_leaked"] == "1.5" and r["opponent_elixir_leaked"] == ""
    assert r["deck_ids"] == "10;20;30;40;50;60;70;80"  # ordenado: o baralho vira uma chave estável
    assert r["opponent_tag"] == "#L2C" and r["is_ladder_tournament"] == "false"
    assert r["king_tower_hp"] == "7728" and r["princess_towers_hp"] == "1956;4231"
    assert r["opponent_princess_towers_hp"] == "" and r["league_number"] == "1"
    assert r["deck_evolution_levels"] == "1;;;;;;;"  # só a carta 10 tem evolução; vazio nas demais
    assert set(r) == set(COLUMNS)


def test_resultados():
    assert row_from_battle(_batalha(coroas=(0, 3)), "#P0Y")["result"] == "loss"
    assert row_from_battle(_batalha(coroas=(1, 1)), "#P0Y")["result"] == "draw"


def test_jogador_fora_da_batalha():
    assert row_from_battle(_batalha(), "#CCC") is None


def test_dois_contra_dois_tem_parceiro():
    r = row_from_battle(_batalha(parceiro="#Q9R"), "#P0Y")
    assert r["teammate_tag"] == "#Q9R"


def test_mesma_batalha_nos_dois_lados_tem_a_mesma_chave():
    a = _batalha(eu="#P0Y", adv="#L2C")
    b = _batalha(eu="#L2C", adv="#P0Y")
    assert battle_id(a) == battle_id(b)
    assert battle_id(a) != battle_id(_batalha(tempo="20261128T120100.000Z"))


def test_corpo_invalido_e_campos_ausentes():
    assert rows_from_body(b"nao e json", "#P0Y") == []
    assert rows_from_body(b'{"reason":"x"}', "#P0Y") == []
    minima = {"battleTime": "20261128T120000.000Z", "team": [{"tag": "#P0Y"}]}
    r = row_from_battle(minima, "#P0Y")
    assert r["result"] == "" and r["deck_ids"] == "" and r["opponent_count"] == "0"


def test_merge_idempotente_e_ordenado():
    corpo = json.dumps([_batalha("20261128T130000.000Z"), _batalha("20261128T120000.000Z")]).encode()
    novas = rows_from_body(corpo, "#P0Y")
    uma_vez = merge_rows([], novas)
    duas_vezes = merge_rows(uma_vez, novas)
    assert uma_vez == duas_vezes and len(uma_vez) == 2
    assert [r["battle_time"] for r in uma_vez] == ["2026-11-28T12:00:00Z", "2026-11-28T13:00:00Z"]


def test_csv_ida_e_volta():
    linhas = merge_rows([], rows_from_body(json.dumps([_batalha()]).encode(), "#P0Y"))
    assert from_csv(to_csv(linhas)) == linhas
