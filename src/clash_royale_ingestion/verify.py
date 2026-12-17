"""Reconciliação diária entre o bronze e o CSV publicado (issue #45).

Para cada jogador, recalcula o `battle_id` de **todas** as batalhas dos objetos do bronze e compara com o
`jogador/<TAG>.csv` publicado:

  faltando  está no bronze e não está no CSV: **o problema** (publicação que falhou ou pulou algo); alerta
  sobrando  está no CSV e não está mais no bronze: aceito (o histórico publicado nunca se perde), só contado

Só lê. Com `--corrigir`, os jogadores com batalhas faltando são republicados do início do bronze (a junção por
`battle_id` só acrescenta o que falta). O bronze só recebe objeto quando há batalha nova (issue #43), então a
conta é feita sobre os objetos que existem, não sobre as consultas.

Uso:
  python -m clash_royale_ingestion.verify                    # jogadores ativos da watchlist (Neon)
  python -m clash_royale_ingestion.verify --tags A,B         # só estas tags (não precisa do Neon)
  python -m clash_royale_ingestion.verify --corrigir         # republica quem tem batalha faltando
  python -m clash_royale_ingestion.verify --dias 30          # só os objetos dos últimos 30 dias (quando o bronze crescer)
Variáveis: GCS_BUCKET, PUBLIC_BUCKET, PSEUDONYM_SECRET e, sem --tags, NEON_DSN. Opcional: HEALTHCHECK_VERIFY_URL.
Saída: 0 tudo conferido, 1 há batalha faltando (depois do reparo, se pedido), 2 fatal.
O resumo (log e Healthchecks) traz só contagens e as tags com problema, nunca nomes.
"""
from __future__ import annotations

import argparse
import gzip
import logging
import os
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .battles import from_csv, rows_from_body
from .healthcheck import Healthcheck
from .publish import listar_bronze, objeto_publico, publicar_jogador
from .pseudonym import Pseudonymizer
from .stores import GcsStore, Store
from .tags import normalize_tag, tag_for_path

log = logging.getLogger("clash_royale_ingestion")


@dataclass
class ResultadoVerificacao:
    tag: str
    esperadas: int = 0       # batalhas distintas nos objetos do bronze
    publicadas: int = 0      # linhas no CSV
    faltando: int = 0
    sobrando: int = 0
    corrigido: bool = False  # havia batalha faltando e o reparo rodou


@dataclass
class ResumoVerificacao:
    jogadores: list[ResultadoVerificacao] = field(default_factory=list)
    falhas: dict[str, str] = field(default_factory=dict)

    @property
    def com_faltando(self) -> list[ResultadoVerificacao]:
        return [j for j in self.jogadores if j.faltando > 0]

    @property
    def faltando(self) -> int:
        return sum(j.faltando for j in self.jogadores)

    @property
    def sobrando(self) -> int:
        return sum(j.sobrando for j in self.jogadores)


def _ids_do_csv(publico: Store, tag: str) -> set[str]:
    atual = publico.read_if_exists(objeto_publico(tag))
    return {r["battle_id"] for r in from_csv(atual[0].decode("utf-8"))} if atual else set()


def _ids_do_bronze(bronze: Store, objetos: list[tuple[datetime, str]], tag: str, ident: Pseudonymizer) -> set[str]:
    ids: set[str] = set()
    for _, nome in objetos:
        ids |= {r["battle_id"] for r in rows_from_body(gzip.decompress(bronze.read(nome)), tag, ident)}
    return ids


def verificar_jogador(bronze: Store, publico: Store, tag: str, ident: Pseudonymizer,
                      por_tag: dict[str, list[tuple[datetime, str]]], corrigir: bool = False,
                      janela: bool = False) -> ResultadoVerificacao:
    """Confere um jogador. Com `janela` (só os objetos recentes), a sobra não é contada: o CSV tem mais história."""
    r = ResultadoVerificacao(tag=normalize_tag(tag))
    objetos = por_tag.get(tag_for_path(tag), [])
    esperadas = _ids_do_bronze(bronze, objetos, tag, ident)
    publicadas = _ids_do_csv(publico, tag)
    r.esperadas, r.publicadas = len(esperadas), len(publicadas)
    r.faltando = len(esperadas - publicadas)
    r.sobrando = 0 if janela else len(publicadas - esperadas)
    if r.faltando and corrigir:
        publicar_jogador(bronze, publico, tag, ident, por_tag, desde_o_inicio=True)
        r.corrigido = True
        publicadas = _ids_do_csv(publico, tag)
        r.publicadas, r.faltando = len(publicadas), len(esperadas - publicadas)
    return r


def verificar(bronze: Store, publico: Store, tags: list[str], ident: Pseudonymizer, corrigir: bool = False,
              dias: int | None = None) -> ResumoVerificacao:
    """Confere todas as tags. A falha de uma não impede as outras."""
    resumo = ResumoVerificacao()
    desde = datetime.now(timezone.utc) - timedelta(days=dias) if dias else None
    por_tag = listar_bronze(bronze, desde)
    for tag in tags:
        try:
            resumo.jogadores.append(verificar_jogador(bronze, publico, tag, ident, por_tag, corrigir, janela=dias is not None))
        except Exception as exc:  # um jogador com problema não derruba os demais
            log.exception("falha ao verificar %s", tag)
            resumo.falhas[normalize_tag(tag)] = f"{type(exc).__name__}: {exc}"
    return resumo


def _texto(resumo: ResumoVerificacao) -> list[str]:
    linhas = [f"jogadores={len(resumo.jogadores)} com_faltando={len(resumo.com_faltando)} faltando={resumo.faltando} "
              f"sobrando={resumo.sobrando} corrigidos={sum(j.corrigido for j in resumo.jogadores)} falhas={len(resumo.falhas)}"]
    linhas += [f"faltando {j.tag}: {j.faltando}" for j in resumo.com_faltando[:10]]
    linhas += [f"falha {t}: {m}" for t, m in list(resumo.falhas.items())[:5]]
    return linhas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tags", help="tags separadas por vírgula; sem isto, os jogadores ativos da watchlist (Neon)")
    parser.add_argument("--corrigir", action="store_true", help="republica quem tem batalha faltando")
    parser.add_argument("--dias", type=int, help="só os objetos do bronze dos últimos N dias")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    saude = Healthcheck.from_env("HEALTHCHECK_VERIFY_URL")
    saude.start()
    texto: list[str] = []
    codigo = _executar(args, texto)
    saude.finish(codigo, "\n".join(texto))
    return codigo


def _executar(args, texto: list[str]) -> int:
    try:
        bronze_bucket, publico_bucket = os.environ["GCS_BUCKET"], os.environ["PUBLIC_BUCKET"]
        ident = Pseudonymizer(os.environ["PSEUDONYM_SECRET"])
    except KeyError as exc:
        log.error("variável de ambiente ausente: %s", exc.args[0])
        texto.append(f"variável de ambiente ausente: {exc.args[0]}")
        return 2
    except ValueError as exc:
        log.error("%s", exc)
        texto.append(str(exc))
        return 2

    repo = None
    run_id = str(uuid.uuid4())
    try:
        if args.tags:
            tags = [normalize_tag(t) for t in args.tags.split(",") if t.strip()]
        else:
            from .repo import Repo

            repo = Repo(os.environ["NEON_DSN"])
            tags = [t for t, _ in repo.publishable_players()]  # os privados (issue #65) só são coletados
        if repo is None and os.environ.get("NEON_DSN"):
            from .repo import Repo

            repo = Repo(os.environ["NEON_DSN"])
        if repo:
            repo.start_verify(run_id, len(tags))
        log.info("conferindo %d jogador(es)%s", len(tags), " (com reparo)" if args.corrigir else "")
        resumo = verificar(GcsStore(bronze_bucket), GcsStore(publico_bucket), tags, ident, args.corrigir, args.dias)
    except Exception as exc:
        log.exception("falha fatal")
        texto.append(f"falha fatal: {type(exc).__name__}: {exc}")
        if repo:
            repo.finish_verify(run_id, "fatal", 0, 0, 0, 0, f"{type(exc).__name__}: {exc}")
        return 2

    texto += _texto(resumo)
    for linha in texto:
        log.info(linha)
    problema = bool(resumo.faltando or resumo.falhas)
    if repo:
        repo.finish_verify(run_id, "partial" if problema else "success", len(resumo.jogadores), len(resumo.com_faltando),
                           resumo.faltando, resumo.sobrando, "; ".join(texto[1:4]) or None)
    return 1 if problema else 0


if __name__ == "__main__":
    sys.exit(main())
