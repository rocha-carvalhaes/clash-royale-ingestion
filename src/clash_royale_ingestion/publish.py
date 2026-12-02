"""Publica o histórico de cada jogador como CSV no bucket público (issue #29).

Lê os objetos do bronze (um por coleta que trouxe batalha nova, com as últimas ~30 batalhas), transforma com `battles.py`
(já pseudonimizado), junta pelo `battle_id` com o `jogador/<TAG>.csv` que já existe e grava de volta.
É idempotente e incremental: o objeto publicado guarda no metadado `processed_until` a hora do último
objeto do bronze processado, e a próxima rodada só relê o que veio dali em diante (com a mesma hora
incluída, por segurança; a junção por `battle_id` absorve a repetição). Quem ainda não tem batalhas
não ganha CSV: a marca fica num objeto vazio `estado/<TAG>`, que a página não lê.
O nome do jogador vai para `jogador/<TAG>.json` (`{"name": ...}`), separado do CSV.

Uso:
  python -m clash_royale_ingestion.publish                 # jogadores ativos da watchlist (Neon)
  python -m clash_royale_ingestion.publish --tags A,B      # só estas tags (não precisa do Neon)
  python -m clash_royale_ingestion.publish --dry-run       # mostra o que faria, sem gravar
Variáveis: GCS_BUCKET (bronze), PUBLIC_BUCKET, PSEUDONYM_SECRET e, sem --tags, NEON_DSN.
Saída: 0 sucesso, 1 falha parcial (algum jogador falhou), 2 fatal.
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import re
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .battles import from_csv, merge_rows, player_name, rows_from_body, to_csv
from .pseudonym import Pseudonymizer
from .stores import GcsStore, Store
from .tags import normalize_tag, tag_for_path

log = logging.getLogger("clash_royale_ingestion")

BASE_BRONZE = "bronze/clash_royale/battlelog/"
FOLGA_DA_LISTAGEM = timedelta(days=1)  # margem sobre o início da última rodada completa, por segurança
CACHE_CONTROL = "public, max-age=300"  # 5 minutos: dado novo aparece logo e o visitante não rebaixa a cada clique
RE_OBJETO = re.compile(r"dt=(\d{4}-\d{2}-\d{2})/hr=(\d{2})/tag=([^/]+)/[^/]+\.json\.gz$")


def objeto_publico(tag: str) -> str:
    return f"jogador/{tag_for_path(tag)}.csv"


def objeto_nome(tag: str) -> str:
    """Nome do próprio jogador, para a página exibir (o CSV não o traz)."""
    return f"jogador/{tag_for_path(tag)}.json"


def objeto_estado(tag: str) -> str:
    """Guarda a marca de quem ainda não tem CSV (jogador sem batalhas)."""
    return f"estado/{tag_for_path(tag)}"


def hora_do_objeto(nome: str) -> tuple[datetime, str] | None:
    """(hora de coleta, tag sem '#') pelo nome do objeto do bronze; None se o nome não for de coleta."""
    m = RE_OBJETO.search(nome)
    if not m:
        return None
    quando = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H").replace(tzinfo=timezone.utc)
    return quando, m.group(3)


def listar_bronze(bronze: Store, desde: datetime | None) -> dict[str, list[tuple[datetime, str]]]:
    """Objetos do bronze agrupados por tag, a partir de `desde` (None = tudo). Lista só os dias necessários."""
    prefixos = [BASE_BRONZE]
    if desde is not None:
        hoje = datetime.now(timezone.utc).date()
        dia = desde.date()
        prefixos = []
        while dia <= hoje + timedelta(days=1):
            prefixos.append(f"{BASE_BRONZE}dt={dia.isoformat()}/")
            dia += timedelta(days=1)
    grupos: dict[str, list[tuple[datetime, str]]] = {}
    for prefixo in prefixos:
        for nome in bronze.list(prefixo):
            info = hora_do_objeto(nome)
            if info is None:
                continue
            quando, tag = info
            if desde is None or quando >= desde.replace(minute=0, second=0, microsecond=0):
                grupos.setdefault(tag, []).append((quando, nome))
    for objetos in grupos.values():
        objetos.sort()
    return grupos


@dataclass
class ResultadoJogador:
    tag: str
    linhas: int = 0
    novas: int = 0
    gravou: bool = False
    bytes_: int = 0
    objetos_lidos: int = 0
    nome_gravou: bool = False


@dataclass
class Resumo:
    jogadores: list[ResultadoJogador] = field(default_factory=list)
    falhas: dict[str, str] = field(default_factory=dict)

    @property
    def bytes_total(self) -> int:
        return sum(j.bytes_ for j in self.jogadores)


def _watermark(metadados: dict[str, str]) -> datetime | None:
    bruto = metadados.get("processed_until")
    return datetime.fromisoformat(bruto) if bruto else None


def _ler_publicado(publico: Store, tag: str) -> tuple[tuple[bytes, dict[str, str]] | None, datetime | None]:
    """(CSV publicado ou None, marca). Sem CSV, a marca vem do objeto de estado, se houver."""
    csv_publicado = publico.read_if_exists(objeto_publico(tag))
    if csv_publicado:
        return csv_publicado, _watermark(csv_publicado[1])
    estado = publico.read_if_exists(objeto_estado(tag))
    return None, _watermark(estado[1]) if estado else None


def publicar_jogador(bronze: Store, publico: Store, tag: str, ident: Pseudonymizer,
                     por_tag: dict[str, list[tuple[datetime, str]]], dry_run: bool = False) -> ResultadoJogador:
    """Atualiza o CSV de um jogador. `por_tag` vem de `listar_bronze` (pode estar incompleto: só o necessário)."""
    nome_csv = objeto_publico(tag)
    resultado = ResultadoJogador(tag=normalize_tag(tag))
    existente, marca = _ler_publicado(publico, tag)
    linhas_existentes = from_csv(existente[0].decode("utf-8")) if existente else []

    objetos = [(q, n) for q, n in por_tag.get(tag_for_path(tag), []) if marca is None or q >= marca]
    novas: list[dict] = []
    ultimo = marca
    nome_visto: tuple[str, str] | None = None
    for quando, nome in objetos:
        corpo = gzip.decompress(bronze.read(nome))
        novas += rows_from_body(corpo, tag, ident)
        achado = player_name(corpo, tag)
        if achado and (nome_visto is None or achado[0] >= nome_visto[0]):
            nome_visto = achado
        resultado.objetos_lidos += 1
        ultimo = quando if ultimo is None or quando > ultimo else ultimo

    juntas = merge_rows(linhas_existentes, novas)
    resultado.linhas = len(juntas)
    resultado.novas = len(juntas) - len(linhas_existentes)
    texto = to_csv(juntas)
    mudou = existente is None or texto != existente[0].decode("utf-8") or ultimo != marca
    if mudou and juntas:
        dados = texto.encode("utf-8")
        resultado.bytes_ = len(dados)
        resultado.gravou = True
        if not dry_run:
            publico.write(
                nome_csv, dados, content_type="text/csv; charset=utf-8", cache_control=CACHE_CONTROL,
                metadata={"processed_until": (ultimo or datetime.now(timezone.utc)).isoformat()},
            )
    elif not juntas and ultimo != marca and not dry_run:
        publico.write(
            objeto_estado(tag), b"", content_type="text/plain", cache_control="no-store",
            metadata={"processed_until": ultimo.isoformat()},
        )
    if nome_visto:
        resultado.nome_gravou = _publicar_nome(publico, tag, nome_visto[1], dry_run)
    return resultado


def _publicar_nome(publico: Store, tag: str, nome: str, dry_run: bool) -> bool:
    """Grava `jogador/<TAG>.json` só quando o nome muda. Devolve True se (re)gravaria."""
    destino = objeto_nome(tag)
    atual = publico.read_if_exists(destino)
    if atual:
        try:
            if json.loads(atual[0]).get("name") == nome:
                return False
        except (ValueError, AttributeError):
            pass  # arquivo corrompido: regrava
    if not dry_run:
        publico.write(
            destino, json.dumps({"name": nome}, ensure_ascii=False).encode("utf-8"),
            content_type="application/json; charset=utf-8", cache_control=CACHE_CONTROL, metadata={},
        )
    return True


def publicar(bronze: Store, publico: Store, tags: list[str], ident: Pseudonymizer, dry_run: bool = False,
             desde_minimo: datetime | None = None) -> Resumo:
    """Publica todas as tags. A falha de uma não impede as outras.

    `desde_minimo`: piso da listagem do bronze. Como o bronze só ganha um objeto quando há batalha nova (issue #43),
    a marca de um jogador parado fica antiga e, sem o piso, arrastaria a listagem para dias e dias atrás. Quem
    chama garante que tudo anterior ao piso já foi publicado para todos (início da última rodada completa com
    sucesso, menos uma folga). Jogador sem marca (novo) continua listando o bronze inteiro.
    """
    resumo = Resumo()
    marcas = [_ler_publicado(publico, tag)[1] for tag in tags]
    desde = None if any(m is None for m in marcas) else min(m for m in marcas if m is not None)
    if desde is not None and desde_minimo is not None and desde_minimo > desde:
        desde = desde_minimo
    por_tag = listar_bronze(bronze, desde)
    for tag in tags:
        try:
            resumo.jogadores.append(publicar_jogador(bronze, publico, tag, ident, por_tag, dry_run))
        except Exception as exc:  # um jogador com problema não derruba os demais
            log.exception("falha ao publicar %s", tag)
            resumo.falhas[normalize_tag(tag)] = f"{type(exc).__name__}: {exc}"
    return resumo


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tags", help="tags separadas por vírgula; sem isto, os jogadores ativos da watchlist (Neon)")
    parser.add_argument("--dry-run", action="store_true", help="não grava nada")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        bronze_bucket, publico_bucket = os.environ["GCS_BUCKET"], os.environ["PUBLIC_BUCKET"]
        ident = Pseudonymizer(os.environ["PSEUDONYM_SECRET"])
    except KeyError as exc:
        log.error("variável de ambiente ausente: %s", exc.args[0])
        return 2
    except ValueError as exc:
        log.error("%s", exc)
        return 2

    repo = None
    run_id = str(uuid.uuid4())
    try:
        if args.tags:
            tags = [normalize_tag(t) for t in args.tags.split(",") if t.strip()]
        else:
            from .repo import Repo

            repo = Repo(os.environ["NEON_DSN"])
            tags = [t for t, _ in repo.active_players()]
        if repo is None and os.environ.get("NEON_DSN") and not args.dry_run:
            from .repo import Repo

            repo = Repo(os.environ["NEON_DSN"])
        ultima_completa = repo.last_full_publish_at() if repo else None  # antes de registrar esta rodada
        desde_minimo = ultima_completa - FOLGA_DA_LISTAGEM if ultima_completa else None
        if repo and not args.dry_run:
            repo.start_publish(run_id, len(tags), full_run=not args.tags)
        log.info("publicando %d jogador(es)%s", len(tags), " (simulação)" if args.dry_run else "")
        resumo = publicar(GcsStore(bronze_bucket), GcsStore(publico_bucket), tags, ident, args.dry_run, desde_minimo)
    except Exception as exc:
        log.exception("falha fatal")
        if repo and not args.dry_run:
            repo.finish_publish(run_id, "fatal", 0, 0, 0, 0, f"{type(exc).__name__}: {exc}")
        return 2

    gravados = sum(j.gravou for j in resumo.jogadores)
    novas = sum(j.novas for j in resumo.jogadores)
    status = "partial" if resumo.falhas else "success"
    nomes = sum(j.nome_gravou for j in resumo.jogadores)
    log.info("jogadores %d, gravados %d, nomes %d, linhas novas %d, bytes %d, falhas %d",
             len(resumo.jogadores), gravados, nomes, novas, resumo.bytes_total, len(resumo.falhas))
    if repo and not args.dry_run:
        mensagem = "; ".join(f"{t}: {m}" for t, m in list(resumo.falhas.items())[:5]) or None
        repo.finish_publish(run_id, status, len(resumo.jogadores), len(resumo.falhas), novas, resumo.bytes_total, mensagem)
    return 1 if resumo.falhas else 0


if __name__ == "__main__":
    sys.exit(main())
