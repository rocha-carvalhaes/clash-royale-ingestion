"""Semeia a watchlist com os adversários que um jogador já enfrentou (issue #65).

Os adversários estão no bronze (`opponent[].tag` dos objetos do jogador de origem), que é privado: o Neon não guarda
as tags e os CSV públicos só têm o identificador pseudonimizado. Os jogadores semeados entram com `publicar = false`:
são **coletados, mas não publicados** no bucket público. Se um deles pedir a própria tag pela página, `pedidos` liga
a publicação e todo o histórico já coletado sai (ver `pedidos.py`).

Uso:
  python -m clash_royale_ingestion.semear_adversarios --origem 2Q0YUJ09R            # só mostra as contagens (padrão)
  python -m clash_royale_ingestion.semear_adversarios --origem 2Q0YUJ09R --gravar   # insere na watchlist
Opções: --min-confrontos N (só quem foi enfrentado N vezes ou mais), --desde AAAA-MM-DD (só batalhas dessa data em
diante), --limite N (os N mais enfrentados). Por padrão, todos. A saída traz só contagens, nunca as tags.
Variáveis: GCS_BUCKET (bronze) e NEON_DSN (para saber quem já está na lista e para gravar).
Saída: 0 sucesso, 2 fatal.
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .publish import listar_bronze
from .stores import GcsStore, Store
from .tags import normalize_tag

log = logging.getLogger("clash_royale_ingestion")

TAG_VALIDA = re.compile(r"^#[0289PYLQGRJCUV]{3,15}$")  # os caracteres que o jogo usa nas tags


@dataclass
class Resultado:
    distintos: int = 0                                          # adversários distintos achados no bronze
    ja_na_lista: int = 0                                        # desses, quantos já estavam na watchlist
    candidatos: list[str] = field(default_factory=list)         # os que entrariam (depois dos filtros)
    por_confrontos: Counter = field(default_factory=Counter)    # quantos candidatos foram enfrentados 1, 2, 3... vezes
    batalhas: int = 0                                           # batalhas distintas lidas


def extrair_adversarios(bronze: Store, origem: str, desde: datetime | None = None) -> tuple[dict[str, set[str]], int]:
    """(tag do adversário -> horários das batalhas contra ele, batalhas distintas lidas). Dedupe por horário e tag."""
    origem = normalize_tag(origem)
    objetos = listar_bronze(bronze, desde).get(origem.lstrip("#"), [])
    confrontos: dict[str, set[str]] = {}
    batalhas: set[str] = set()
    for _, nome in objetos:
        try:
            corpo = json.loads(gzip.decompress(bronze.read(nome)))
        except (OSError, ValueError):
            log.warning("objeto ilegível ignorado: %s", nome)
            continue
        if not isinstance(corpo, list):
            continue
        for batalha in corpo:
            if not isinstance(batalha, dict) or not batalha.get("battleTime"):
                continue
            quando = batalha["battleTime"]
            if desde is not None and datetime.strptime(quando, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=timezone.utc) < desde:
                continue
            time_ = {normalize_tag(p["tag"]) for p in batalha.get("team", []) if p.get("tag")}
            if origem not in time_:
                continue
            batalhas.add(quando)
            for p in batalha.get("opponent", []):
                if not p.get("tag"):
                    continue
                tag = normalize_tag(p["tag"])
                if tag != origem and TAG_VALIDA.match(tag):
                    confrontos.setdefault(tag, set()).add(quando)
    return confrontos, len(batalhas)


def escolher(confrontos: dict[str, set[str]], ja_na_lista: set[str], *, min_confrontos: int = 1,
             limite: int | None = None) -> Resultado:
    """Aplica os filtros. Ordena por mais enfrentados e, no empate, pelo confronto mais recente."""
    r = Resultado(distintos=len(confrontos))
    novos = {t: q for t, q in confrontos.items() if t not in ja_na_lista}
    r.ja_na_lista = len(confrontos) - len(novos)
    escolhidos = sorted(t for t, q in novos.items() if len(q) >= min_confrontos)  # desempate estável pela tag
    escolhidos.sort(key=lambda t: max(novos[t]), reverse=True)                     # depois, o confronto mais recente
    escolhidos.sort(key=lambda t: len(novos[t]), reverse=True)                     # por fim, o mais enfrentado
    if limite is not None:
        escolhidos = escolhidos[:limite]
    r.candidatos = escolhidos
    r.por_confrontos = Counter(len(novos[t]) for t in escolhidos)
    return r


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--origem", required=True, help="tag do jogador cujos adversários serão semeados (com ou sem #)")
    parser.add_argument("--min-confrontos", type=int, default=1)
    parser.add_argument("--desde", help="AAAA-MM-DD: só batalhas dessa data em diante")
    parser.add_argument("--limite", type=int, help="os N mais enfrentados")
    parser.add_argument("--gravar", action="store_true", help="insere na watchlist (sem isto, só mostra as contagens)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        origem = normalize_tag(args.origem)
        desde = datetime.strptime(args.desde, "%Y-%m-%d").replace(tzinfo=timezone.utc) if args.desde else None
        bronze_bucket = os.environ["GCS_BUCKET"]
    except KeyError as exc:
        log.error("variável de ambiente ausente: %s", exc.args[0])
        return 2
    except ValueError as exc:
        log.error("argumento inválido: %s", exc)
        return 2
    if not TAG_VALIDA.match(origem):
        log.error("tag de origem inválida")
        return 2
    dsn = os.environ.get("NEON_DSN")
    if args.gravar and not dsn:
        log.error("--gravar exige NEON_DSN")
        return 2

    repo = None
    try:
        confrontos, batalhas = extrair_adversarios(GcsStore(bronze_bucket), origem, desde)
        ja_na_lista: set[str] = set()
        if dsn:
            from .repo import Repo

            repo = Repo(dsn)
            ja_na_lista = repo.all_player_tags()
        else:
            log.warning("sem NEON_DSN: não dá para saber quem já está na lista (as contagens incluem esses jogadores)")
        r = escolher(confrontos, ja_na_lista, min_confrontos=args.min_confrontos, limite=args.limite)
        log.info("batalhas lidas: %d | adversários distintos: %d | já na lista: %d | entrariam: %d",
                 batalhas, r.distintos, r.ja_na_lista, len(r.candidatos))
        if r.candidatos:
            log.info("por número de confrontos: %s", ", ".join(f"{n}×: {q}" for n, q in sorted(r.por_confrontos.items())))
        if not args.gravar:
            log.info("simulação: nada foi gravado. Use --gravar para inserir (com publicar = false).")
            return 0
        entraram = repo.seed_private_players(r.candidatos, origem=f"adversario:{origem}")
        log.info("inseridos na watchlist (coleta sem publicação): %d", entraram)
        return 0
    except Exception:
        log.exception("falha fatal")
        return 2
    finally:
        if repo is not None:
            repo.close()


if __name__ == "__main__":
    sys.exit(main())
