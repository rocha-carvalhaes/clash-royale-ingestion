"""Publica o histórico de cada jogador como CSV no bucket público (issue #29).

Lê os objetos do bronze (um por coleta que trouxe batalha nova, com as últimas ~30 batalhas), transforma com `battles.py`
(já pseudonimizado), junta pelo `battle_id` com o `jogador/<TAG>.csv` que já existe e grava de volta.
É idempotente e incremental: o objeto publicado guarda no metadado `processed_until` a hora do último
objeto do bronze processado, e a próxima rodada só relê o que veio dali em diante (com a mesma hora
incluída, por segurança; a junção por `battle_id` absorve a repetição). Quem ainda não tem batalhas
não ganha CSV: a marca fica num objeto vazio `estado/<TAG>`, que a página não lê.
O nome do jogador e **de quando são os dados** vão para `jogador/<TAG>.json`, separado do CSV:
`{"name", "collected_at", "last_battle_at", "battles", "gap_suspected"}` (issue #44). Os campos de atualidade vêm do
Neon (rodada diária) ou da própria coleta (publicação encadeada, só dos jogadores consultados).

Uso:
  python -m clash_royale_ingestion.publish                 # jogadores ativos da watchlist (Neon)
  python -m clash_royale_ingestion.publish --tags A,B      # só estas tags (não precisa do Neon)
  python -m clash_royale_ingestion.publish --dry-run       # mostra o que faria, sem gravar
Variáveis: GCS_BUCKET (bronze), PUBLIC_BUCKET, PSEUDONYM_SECRET e, sem --tags, NEON_DSN. Opcional: HEALTHCHECK_PUBLISH_URL
(Healthchecks.io: avisa se a publicação não rodou ou falhou; não vale para --dry-run).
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
from .healthcheck import Healthcheck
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


@dataclass(frozen=True)
class Frescor:
    """De quando são os dados de um jogador."""

    collected_at: datetime                  # última consulta bem-sucedida à API
    last_battle_at: datetime | None = None  # batalha mais recente que já vimos
    gap_suspected: bool = False             # a última consulta suspeitou de lacuna (log cheio e tudo novo)


@dataclass(frozen=True)
class ColetaFeita:
    """O que a coleta devolve à publicação encadeada: o frescor e quantas batalhas novas a consulta trouxe."""

    frescor: Frescor
    novas: int = 0


@dataclass
class ResultadoJogador:
    tag: str
    linhas: int = 0
    novas: int = 0
    gravou: bool = False
    bytes_: int = 0
    objetos_lidos: int = 0
    json_gravou: bool = False  # `jogador/<TAG>.json` (nome e atualidade) foi (re)gravado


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
                     por_tag: dict[str, list[tuple[datetime, str]]], dry_run: bool = False,
                     frescor: Frescor | None = None, desde_o_inicio: bool = False) -> ResultadoJogador:
    """Atualiza o CSV e o JSON de um jogador. `por_tag` vem de `listar_bronze` (pode estar incompleto: só o necessário).

    `desde_o_inicio`: ignora a marca e relê todos os objetos de `por_tag`; é o reparo da reconciliação (`verify.py`).
    """
    nome_csv = objeto_publico(tag)
    resultado = ResultadoJogador(tag=normalize_tag(tag))
    existente, marca = _ler_publicado(publico, tag)
    linhas_existentes = from_csv(existente[0].decode("utf-8")) if existente else []

    objetos = [(q, n) for q, n in por_tag.get(tag_for_path(tag), []) if desde_o_inicio or marca is None or q >= marca]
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
    resultado.json_gravou = _publicar_json(publico, tag, nome_visto[1] if nome_visto else None, frescor, resultado.linhas, dry_run)
    return resultado


def _iso(quando: datetime | None) -> str | None:
    """"2026-12-02T20:00:05Z": UTC, em segundos, como `battle_time` do CSV."""
    return quando.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ") if quando else None


def _ler_json(publico: Store, tag: str) -> dict:
    atual = publico.read_if_exists(objeto_nome(tag))
    if not atual:
        return {}
    try:
        lido = json.loads(atual[0])
        return lido if isinstance(lido, dict) else {}
    except ValueError:
        return {}  # arquivo corrompido: regrava


def _publicar_json(publico: Store, tag: str, nome: str | None, frescor: Frescor | None, linhas: int | None,
                   dry_run: bool) -> bool:
    """Grava `jogador/<TAG>.json` só quando o conteúdo muda. Devolve True se (re)gravaria.

    O nome vem da batalha mais recente do bronze; sem ele, vale o que o arquivo já tem. Sem nome conhecido não há
    arquivo (quem não tem batalhas não aparece). Os campos de atualidade vêm de `frescor`; sem ele, o que já estava
    no arquivo é mantido. `linhas` (batalhas no CSV) nulo mantém o `battles` anterior.
    """
    anterior = _ler_json(publico, tag)
    nome_final = nome or anterior.get("name")
    if not nome_final:
        return False
    novo: dict = {"name": nome_final}
    if frescor is not None:
        novo["collected_at"] = _iso(frescor.collected_at)
        novo["last_battle_at"] = _iso(frescor.last_battle_at)
        novo["battles"] = linhas if linhas is not None else anterior.get("battles")
        novo["gap_suspected"] = frescor.gap_suspected
    else:
        novo.update({k: anterior[k] for k in ("collected_at", "last_battle_at", "battles", "gap_suspected") if k in anterior})
    if anterior == novo:
        return False
    if not dry_run:
        publico.write(
            objeto_nome(tag), json.dumps(novo, ensure_ascii=False).encode("utf-8"),
            content_type="application/json; charset=utf-8", cache_control=CACHE_CONTROL, metadata={},
        )
    return True


def publicar_metadados(publico: Store, tag: str, frescor: Frescor, dry_run: bool = False) -> bool:
    """Só atualiza de quando são os dados (sem ler o CSV nem o bronze): para quem foi consultado sem batalha nova."""
    return _publicar_json(publico, tag, None, frescor, None, dry_run)


def publicar(bronze: Store, publico: Store, tags: list[str], ident: Pseudonymizer, dry_run: bool = False,
             desde_minimo: datetime | None = None, frescores: dict[str, Frescor] | None = None) -> Resumo:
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
            frescor = (frescores or {}).get(normalize_tag(tag))
            resumo.jogadores.append(publicar_jogador(bronze, publico, tag, ident, por_tag, dry_run, frescor))
        except Exception as exc:  # um jogador com problema não derruba os demais
            log.exception("falha ao publicar %s", tag)
            resumo.falhas[normalize_tag(tag)] = f"{type(exc).__name__}: {exc}"
    return resumo


def publicar_coletados(bronze: Store, publico: Store, coletas: dict[str, ColetaFeita], ident: Pseudonymizer,
                       dry_run: bool = False) -> Resumo:
    """Publicação encadeada (issue #44): só dos jogadores que a coleta acabou de consultar.

    Quem trouxe batalha nova passa pelo CSV e pelo JSON; quem não trouxe só tem o JSON atualizado (de quando são os
    dados), sem ler o CSV nem o bronze. A falha de um jogador não impede os outros.
    """
    resumo = Resumo()
    com_novas = [t for t, c in coletas.items() if c.novas > 0]
    if com_novas:
        # Os objetos são desta hora: o que for mais velho que um dia a rodada diária completa já tratou.
        piso = datetime.now(timezone.utc) - FOLGA_DA_LISTAGEM
        parcial = publicar(bronze, publico, com_novas, ident, dry_run, desde_minimo=piso,
                           frescores={normalize_tag(t): c.frescor for t, c in coletas.items()})
        resumo.jogadores += parcial.jogadores
        resumo.falhas.update(parcial.falhas)
    for tag, coleta in coletas.items():
        if coleta.novas > 0:
            continue
        try:
            resumo.jogadores.append(
                ResultadoJogador(tag=normalize_tag(tag), json_gravou=publicar_metadados(publico, tag, coleta.frescor, dry_run))
            )
        except Exception as exc:
            log.exception("falha ao publicar a atualidade de %s", tag)
            resumo.falhas[normalize_tag(tag)] = f"{type(exc).__name__}: {exc}"
    return resumo


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tags", help="tags separadas por vírgula; sem isto, os jogadores ativos da watchlist (Neon)")
    parser.add_argument("--dry-run", action="store_true", help="não grava nada")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    # Healthchecks.io (issue #47): avisa se a publicação não rodou ou falhou. Simulação não conta como rodada.
    saude = Healthcheck.from_env("HEALTHCHECK_PUBLISH_URL")
    if not args.dry_run:
        saude.start()
    resumo_texto: list[str] = []
    codigo = _executar(args, resumo_texto)
    if not args.dry_run:
        saude.finish(codigo, "\n".join(resumo_texto))
    return codigo


def _executar(args, resumo_texto: list[str]) -> int:

    try:
        bronze_bucket, publico_bucket = os.environ["GCS_BUCKET"], os.environ["PUBLIC_BUCKET"]
        ident = Pseudonymizer(os.environ["PSEUDONYM_SECRET"])
    except KeyError as exc:
        log.error("variável de ambiente ausente: %s", exc.args[0])
        resumo_texto.append(f"variável de ambiente ausente: {exc.args[0]}")
        return 2
    except ValueError as exc:
        log.error("%s", exc)
        resumo_texto.append(str(exc))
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
        if repo is None and os.environ.get("NEON_DSN") and not args.dry_run:
            from .repo import Repo

            repo = Repo(os.environ["NEON_DSN"])
        ultima_completa = repo.last_full_publish_at() if repo else None  # antes de registrar esta rodada
        desde_minimo = ultima_completa - FOLGA_DA_LISTAGEM if ultima_completa else None
        if repo and not args.dry_run:
            repo.start_publish(run_id, len(tags), full_run=not args.tags)
        log.info("publicando %d jogador(es)%s", len(tags), " (simulação)" if args.dry_run else "")
        frescores = repo.player_freshness() if repo else None
        resumo = publicar(GcsStore(bronze_bucket), GcsStore(publico_bucket), tags, ident, args.dry_run, desde_minimo, frescores)
    except Exception as exc:
        log.exception("falha fatal")
        resumo_texto.append(f"falha fatal: {type(exc).__name__}: {exc}")
        if repo and not args.dry_run:
            repo.finish_publish(run_id, "fatal", 0, 0, 0, 0, f"{type(exc).__name__}: {exc}")
        return 2

    gravados = sum(j.gravou for j in resumo.jogadores)
    novas = sum(j.novas for j in resumo.jogadores)
    status = "partial" if resumo.falhas else "success"
    jsons = sum(j.json_gravou for j in resumo.jogadores)
    log.info("jogadores %d, gravados %d, jsons %d, linhas novas %d, bytes %d, falhas %d",
             len(resumo.jogadores), gravados, jsons, novas, resumo.bytes_total, len(resumo.falhas))
    resumo_texto.append(f"jogadores={len(resumo.jogadores)} gravados={gravados} jsons={jsons} novas={novas} falhas={len(resumo.falhas)}")
    resumo_texto += [f"{t}: {m}" for t, m in list(resumo.falhas.items())[:5]]
    if repo and not args.dry_run:
        mensagem = "; ".join(f"{t}: {m}" for t, m in list(resumo.falhas.items())[:5]) or None
        repo.finish_publish(run_id, status, len(resumo.jogadores), len(resumo.falhas), novas, resumo.bytes_total, mensagem, metadata_files=jsons)
    return 1 if resumo.falhas else 0


if __name__ == "__main__":
    sys.exit(main())
