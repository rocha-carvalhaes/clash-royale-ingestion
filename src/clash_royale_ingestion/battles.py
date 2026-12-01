"""Transforma o corpo bruto do battlelog em linhas de CSV, uma por batalha (issue #29).

Só leitura do bruto: o objeto no GCS nunca é alterado. A mesma batalha aparece em várias coletas
(a API devolve as mais recentes) e no log dos dois jogadores, então cada linha tem uma chave
única (`battle_id`) e a junção com o que já existe é idempotente.

Os campos seguem o formato público do battlelog da API do Clash Royale. Campo ausente vira célula
vazia, nunca quebra a linha.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import datetime, timezone

from .tags import normalize_tag

COLUMNS = [
    "battle_id", "battle_time", "type", "game_mode_id", "game_mode_name", "arena_id", "arena_name",
    "is_ladder_tournament", "deck_selection", "result", "crowns", "opponent_crowns",
    "starting_trophies", "trophy_change", "elixir_leaked", "teammate_tag", "opponent_count",
    "opponent_tag", "opponent_name", "opponent_starting_trophies", "opponent_trophy_change",
    "opponent_elixir_leaked", "deck_ids", "deck_names", "deck_levels",
    "opponent_deck_ids", "opponent_deck_names", "opponent_deck_levels",
]


def _parse_time(valor: str) -> datetime:
    return datetime.strptime(valor, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=timezone.utc)


def battle_id(battle: dict) -> str:
    """Chave da batalha: horário e todos os jogadores, ordenados. É a mesma nos dois lados."""
    tags = sorted(normalize_tag(p["tag"]) for lado in ("team", "opponent") for p in battle.get(lado, []) if p.get("tag"))
    base = f"{battle['battleTime']}|{'|'.join(tags)}"
    return hashlib.sha1(base.encode()).hexdigest()[:16]


def _deck(jogador: dict) -> tuple[str, str, str]:
    """(ids, nomes, níveis), alinhados e ordenados pelo id da carta; o baralho vira uma chave estável."""
    cartas = sorted(jogador.get("cards") or [], key=lambda c: c.get("id", 0))
    return (
        ";".join(str(c.get("id", "")) for c in cartas),
        ";".join(str(c.get("name", "")) for c in cartas),
        ";".join(str(c.get("level", "")) for c in cartas),
    )


def _val(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def _resultado(coroas: int | None, coroas_adv: int | None) -> str:
    if coroas is None or coroas_adv is None:
        return ""
    return "win" if coroas > coroas_adv else "loss" if coroas < coroas_adv else "draw"


def row_from_battle(battle: dict, subject_tag: str) -> dict | None:
    """Linha da batalha do ponto de vista do jogador `subject_tag`; None se ele não estiver nela."""
    alvo = normalize_tag(subject_tag)
    time_ = battle.get("battleTime")
    if not time_:
        return None
    time_ = _parse_time(time_)
    team = battle.get("team") or []
    eu = next((p for p in team if p.get("tag") and normalize_tag(p["tag"]) == alvo), None)
    if eu is None:
        return None
    parceiro = next((p for p in team if p is not eu), None)
    adversarios = battle.get("opponent") or []
    adv = adversarios[0] if adversarios else {}
    ids, nomes, niveis = _deck(eu)
    a_ids, a_nomes, a_niveis = _deck(adv)
    modo, arena = battle.get("gameMode") or {}, battle.get("arena") or {}
    return {
        "battle_id": battle_id(battle),
        "battle_time": time_.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "type": _val(battle.get("type")),
        "game_mode_id": _val(modo.get("id")),
        "game_mode_name": _val(modo.get("name")),
        "arena_id": _val(arena.get("id")),
        "arena_name": _val(arena.get("name")),
        "is_ladder_tournament": _val(battle.get("isLadderTournament")),
        "deck_selection": _val(battle.get("deckSelection")),
        "result": _resultado(eu.get("crowns"), adv.get("crowns")),
        "crowns": _val(eu.get("crowns")),
        "opponent_crowns": _val(adv.get("crowns")),
        "starting_trophies": _val(eu.get("startingTrophies")),
        "trophy_change": _val(eu.get("trophyChange")),
        "elixir_leaked": _val(eu.get("elixirLeaked")),
        "teammate_tag": normalize_tag(parceiro["tag"]) if parceiro and parceiro.get("tag") else "",
        "opponent_count": str(len(adversarios)),
        "opponent_tag": normalize_tag(adv["tag"]) if adv.get("tag") else "",
        "opponent_name": _val(adv.get("name")),
        "opponent_starting_trophies": _val(adv.get("startingTrophies")),
        "opponent_trophy_change": _val(adv.get("trophyChange")),
        "opponent_elixir_leaked": _val(adv.get("elixirLeaked")),
        "deck_ids": ids, "deck_names": nomes, "deck_levels": niveis,
        "opponent_deck_ids": a_ids, "opponent_deck_names": a_nomes, "opponent_deck_levels": a_niveis,
    }


def rows_from_body(body: bytes, subject_tag: str) -> list[dict]:
    """Linhas de um corpo bruto do battlelog. Corpo que não é uma lista de batalhas dá lista vazia."""
    try:
        battles = json.loads(body)
    except ValueError:
        return []
    if not isinstance(battles, list):
        return []
    linhas = (row_from_battle(b, subject_tag) for b in battles if isinstance(b, dict))
    return [r for r in linhas if r is not None]


def merge_rows(existentes: list[dict], novas: list[dict]) -> list[dict]:
    """Junta sem duplicar por `battle_id` (a linha já existente vence) e ordena por horário."""
    por_id = {r["battle_id"]: r for r in novas}
    por_id.update({r["battle_id"]: r for r in existentes})
    return sorted(por_id.values(), key=lambda r: (r["battle_time"], r["battle_id"]))


def to_csv(linhas: list[dict]) -> str:
    saida = io.StringIO()
    escritor = csv.DictWriter(saida, fieldnames=COLUMNS, lineterminator="\n")
    escritor.writeheader()
    escritor.writerows(linhas)
    return saida.getvalue()


def from_csv(texto: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(texto)))
