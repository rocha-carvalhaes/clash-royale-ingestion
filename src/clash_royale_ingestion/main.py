from __future__ import annotations

import json
import logging
import socket
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .api import ClashRoyaleClient
from .config import Config
from .disjuntor import Disjuntor
from .healthcheck import Healthcheck
from .paths import battlelog_object_name
from .publish import ColetaFeita, Frescor, publicar_coletados
from .pseudonym import Pseudonymizer
from .repo import BattleStats, Repo, battle_stats, battle_times
from .schedule import Agenda, decidir
from .semear_adversarios import adversarios_do_corpo, escolher_expulsos
from .storage import BronzeWriter
from .stores import GcsStore

log = logging.getLogger("clash_royale_ingestion")

EXIT_SUCCESS, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2


def _log(event: str, **fields) -> None:
    log.info(json.dumps({"event": event, "ts": datetime.now(timezone.utc).isoformat(), **fields},
                        default=str))


@dataclass
class RunStats:
    tags_total: int = 0
    tags_ok: int = 0
    tags_failed: int = 0
    bytes_total: int = 0
    battles_total: int = 0
    new_battles_total: int = 0
    faixas: dict[str, int] = field(default_factory=dict)  # jogadores por faixa de agendamento (coleta adaptativa)
    coletas: dict[str, ColetaFeita] = field(default_factory=dict)  # quem foi consultado com sucesso: entrada da publicação encadeada
    falhas_por_codigo: dict[str, int] = field(default_factory=dict)  # falhas por código HTTP (ou classe, sem código), para o resumo do run_log
    api_fora: bool = False          # o disjuntor encerrou a rodada (issue #63)
    nao_consultados: int = 0        # jogadores que ficaram para a rodada seguinte por causa disso
    adversarios: dict[str, datetime] = field(default_factory=dict)  # semeados nesta rodada: tag -> confronto mais recente (issue #65)
    semeados_novos: int = 0
    saidos_pelo_teto: int = 0


def run_status(stats: RunStats, fatal: bool) -> tuple[str, int]:
    """Status gravado em run_log e exit code correspondente."""
    if fatal:
        return "fatal", EXIT_FATAL
    if stats.tags_failed:
        return "partial", EXIT_PARTIAL
    return "success", EXIT_SUCCESS


def resumo_falhas(stats: RunStats) -> str | None:
    """Texto curto para `run_log.error_message` quando há falhas: quantas, de que tipo e se a rodada parou cedo."""
    if not stats.tags_failed:
        return None
    tipos = ", ".join(f"{n}×{codigo}" for codigo, n in sorted(stats.falhas_por_codigo.items(), key=lambda kv: (-kv[1], kv[0])))
    texto = f"{stats.tags_failed} falhas" + (f": {tipos}" if tipos else "")
    if stats.api_fora:
        texto += (f"; API do jogo fora do ar, rodada encerrada cedo ({stats.nao_consultados} jogador(es) "
                  "ficam para a próxima rodada)")
    return texto


def deve_gravar_no_bronze(body: bytes | None, battles: BattleStats | None) -> bool:
    """Só grava no bronze quando a consulta traz batalha nova (issue #43).

    Com consultas de hora em hora, quase todas devolveriam uma cópia idêntica da anterior. O que não se grava não
    se perde: o corpo igual não traz nada além do que já está no bronze. Toda consulta continua registrada no
    `fetch_log` (com `gcs_uri` vazio quando não gravou). Corpo que não é uma lista de batalhas (`battles` nulo)
    é gravado sempre, porque é o único rastro de uma resposta estranha da API.
    """
    if body is None:
        return False
    return battles is None or battles.new_count > 0


def vencimento_chegou(arquivo: str, agora: datetime) -> bool:
    """Lê o arquivo com o próximo vencimento. Sem arquivo, ou com conteúdo estranho, é hora de rodar."""
    try:
        return agora >= datetime.fromisoformat(Path(arquivo).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return True


def gravar_vencimento(arquivo: str, quando: datetime | None) -> None:
    """Guarda o horário do próximo vencimento; o cron seguinte sai sem acordar o banco antes dele."""
    try:
        if quando is None:
            Path(arquivo).unlink(missing_ok=True)
        else:
            Path(arquivo).write_text(quando.isoformat(), encoding="utf-8")
    except OSError as exc:  # sem o arquivo o cron só roda a cada 15 min e consulta o banco: nunca fatal
        _log("next_due_file_failed", error=repr(exc))


def _semear_adversarios(cfg: Config, repo: Repo, stats: RunStats) -> None:
    """Insere os adversários das batalhas novas (como privados) e aplica o teto. Nunca derruba a coleta (issue #65)."""
    if not cfg.seed_opponents:
        return
    try:
        if stats.adversarios:
            origem = ",".join(sorted(repo.origin_players()))
            stats.semeados_novos = repo.seed_private_players(stats.adversarios, origem=f"adversario:{origem}")
        expulsos = escolher_expulsos(repo.active_seeded(), cfg.opponent_cap)
        if expulsos:
            repo.deactivate(expulsos, "teto")
            stats.saidos_pelo_teto = len(expulsos)
        _log("opponents_seeded", seen=len(stats.adversarios), new=stats.semeados_novos, left_by_cap=stats.saidos_pelo_teto,
             cap=cfg.opponent_cap)
    except Exception:
        log.exception("falha ao semear os adversários")


def _ingest(cfg: Config, repo: Repo, run_id: str, stats: RunStats, *, writer=None, api=None) -> str | None:
    """Processa a watchlist. Retorna a mensagem de erro fatal, ou None.

    Coleta adaptativa (`cfg.adaptive_mode`): `off` consulta todos, como sempre; `shadow` consulta todos e também
    calcula e grava o agendamento; `on` consulta só quem venceu e grava o agendamento.
    """
    writer = writer or BronzeWriter(cfg.gcs_bucket)
    api = api or ClashRoyaleClient(cfg.api_token, cfg.api_base, cfg.request_interval_s,
                                   cfg.max_retries, cfg.timeout_s)
    modo = cfg.adaptive_mode
    players = repo.due_players(datetime.now(timezone.utc)) if modo == "on" else repo.active_players()
    agendas = repo.schedule_states() if modo != "off" else {}
    stats.tags_total = len(players)
    repo.update_run_total(run_id, stats.tags_total)
    _log("run_start", run_id=run_id, tags=stats.tags_total, adaptive_mode=modo)

    origens = repo.origin_players() if cfg.seed_opponents else set()   # quem semeia os adversários (issue #65)
    disjuntor = Disjuntor(cfg.api_outage_threshold if modo == "on" else 0)
    for posicao, (tag, previous_battle_at) in enumerate(players, start=1):
        fetch_id = uuid.uuid4()
        requested_at = datetime.now(timezone.utc)
        res = api.battlelog(tag)
        error_class, gcs_uri = res.error_class, None
        battles = battle_stats(res.body, previous_battle_at) if res.body is not None else None
        if deve_gravar_no_bronze(res.body, battles):
            try:
                gcs_uri = writer.write(battlelog_object_name(tag, fetch_id, requested_at), res.body)
            except Exception as exc:  # falha no GCS não pode apagar o registro da chamada
                error_class = "storage_error"
                _log("storage_failed", tag=tag, error=repr(exc))
        decisao = None
        if modo != "off":
            agenda = agendas.get(tag, Agenda())
            tempos = battle_times(res.body) if res.body is not None else None
            if error_class is None and tempos is not None and battles is not None:
                decisao = decidir(agenda, tempos, requested_at, novas=battles.new_count,
                                  primeira=previous_battle_at is None)
            else:  # falha da API, do bronze ou corpo que não é uma lista de batalhas: tenta de novo mais cedo
                decisao = decidir(agenda, [], requested_at, novas=0, primeira=False, falhou=True)
            repo.set_schedule(tag, decisao)
            stats.faixas[decisao.faixa] = stats.faixas.get(decisao.faixa, 0) + 1
        repo.log_fetch(fetch_id=fetch_id, endpoint="battlelog", subject_tag=tag,
                       run_id=run_id, requested_at=requested_at,
                       status_code=res.status_code, error_class=error_class,
                       latency_ms=res.latency_ms,
                       bytes_=len(res.body) if res.body else None, gcs_uri=gcs_uri,
                       battles_count=battles.count if battles else None,
                       new_battles_count=battles.new_count if battles else None,
                       gap_suspected=decisao.lacuna if decisao else None)
        if error_class is None:
            repo.mark_fetched(tag, requested_at, battles.latest if battles else None)
            ultima = max((t for t in (previous_battle_at, battles.latest if battles else None) if t), default=None)
            stats.coletas[tag] = ColetaFeita(
                Frescor(requested_at, ultima, bool(decisao and decisao.lacuna)), battles.new_count if battles else 0
            )
            disjuntor.registrar(None)
            if tag in origens and res.body is not None:
                for adv, quando in adversarios_do_corpo(res.body, tag, previous_battle_at).items():
                    if adv not in stats.adversarios or quando > stats.adversarios[adv]:
                        stats.adversarios[adv] = quando
            stats.tags_ok += 1
            stats.bytes_total += len(res.body)
            if battles:
                stats.battles_total += battles.count
                stats.new_battles_total += battles.new_count
            continue
        stats.tags_failed += 1
        codigo = str(res.status_code) if res.status_code and error_class != "storage_error" else error_class
        stats.falhas_por_codigo[codigo] = stats.falhas_por_codigo.get(codigo, 0) + 1
        _log("fetch_failed", tag=tag, status=res.status_code, error=error_class)
        if error_class == "forbidden":
            return "403: IP de saída não está cadastrado na chave da API"
        if disjuntor.registrar(error_class):
            stats.api_fora, stats.nao_consultados = True, len(players) - posicao
            _log("api_outage", failures_in_a_row=disjuntor.seguidas, not_queried=stats.nao_consultados)
            break
    _semear_adversarios(cfg, repo, stats)
    if modo == "on":
        gravar_vencimento(cfg.next_due_file, repo.earliest_due())
    return None


def _publicar_apos_coleta(cfg: Config, repo: Repo, run_id: str, stats: RunStats, *, bronze=None, publico=None) -> tuple[int, str | None]:
    """Publicação encadeada (issue #44): publica só quem a coleta acabou de consultar. Devolve (falhas, mensagem).

    Nunca levanta: uma falha aqui não apaga o resultado da coleta, mas vira status `partial` e alerta.
    """
    privados = repo.private_tags()  # adversários semeados (issue #65): coletados, nunca publicados
    coletas = {t: c for t, c in stats.coletas.items() if t not in privados}
    if not coletas:
        return 0, None
    pub_id = f"{run_id}-pub"
    try:
        repo.start_publish(pub_id, len(coletas), full_run=False)
        resumo = publicar_coletados(
            bronze or GcsStore(cfg.gcs_bucket), publico or GcsStore(cfg.public_bucket), coletas,
            Pseudonymizer(cfg.pseudonym_secret or ""),
        )
    except Exception as exc:
        mensagem = f"{type(exc).__name__}: {exc}"
        log.exception("publicação encadeada falhou")
        try:
            repo.finish_publish(pub_id, "fatal", 0, 0, 0, 0, mensagem)
        except Exception:
            log.exception("falha ao gravar publish_log")
        return 1, mensagem
    mensagem = "; ".join(f"{t}: {m}" for t, m in list(resumo.falhas.items())[:5]) or None
    novas = sum(j.novas for j in resumo.jogadores)
    jsons = sum(j.json_gravou for j in resumo.jogadores)
    try:
        repo.finish_publish(pub_id, "partial" if resumo.falhas else "success", len(resumo.jogadores), len(resumo.falhas),
                            novas, resumo.bytes_total, mensagem, metadata_files=jsons)
    except Exception:
        log.exception("falha ao gravar publish_log")
    _log("publish_chained", players=len(resumo.jogadores), json_files=jsons, new_battles=novas, failures=len(resumo.falhas))
    return len(resumo.falhas), mensagem


def run(cfg: Config) -> int:
    if cfg.adaptive_mode == "on" and not vencimento_chegou(cfg.next_due_file, datetime.now(timezone.utc)):
        return EXIT_SUCCESS  # nada venceu: sai sem acordar o Neon nem avisar o Healthchecks
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stats = RunStats()
    health = Healthcheck(cfg.healthcheck_ping_url)
    health.start()
    repo: Repo | None = None
    inicio = time.monotonic()
    status, exit_code, error_message = "crashed", EXIT_FATAL, None
    try:
        repo = Repo(cfg.neon_dsn)
        repo.start_run(run_id, socket.gethostname())
        fatal = _ingest(cfg, repo, run_id, stats)
        error_message = fatal
        status, exit_code = run_status(stats, fatal=fatal is not None)
        if cfg.publish_after_collect and fatal is None:
            falhas, msg = _publicar_apos_coleta(cfg, repo, run_id, stats)
            if falhas:
                status, exit_code, error_message = "partial", max(exit_code, EXIT_PARTIAL), f"publicação encadeada: {msg}"
        resumo = resumo_falhas(stats)  # o motivo das falhas da coleta vai para o run_log, junto com o da publicação, se houver
        if fatal is None and resumo:
            error_message = f"{error_message}; {resumo}" if error_message else resumo
        duracao = time.monotonic() - inicio
        if fatal is None and cfg.run_slow_seconds and duracao > cfg.run_slow_seconds:  # a rodada se aproxima do intervalo do cron
            lenta = f"rodada lenta: {duracao / 60:.1f} min para {stats.tags_total} jogadores (limite {cfg.run_slow_seconds / 60:.0f} min)"
            _log("run_slow", seconds=round(duracao), players=stats.tags_total)
            error_message = f"{error_message}; {lenta}" if error_message else lenta
            if status == "success":
                status, exit_code = "partial", max(exit_code, EXIT_PARTIAL)
    except Exception as exc:  # qualquer erro inesperado vira 'crashed' no run_log e alerta
        error_message = f"{type(exc).__name__}: {exc}"
        log.exception("run_crashed")
    finally:
        if repo is not None:
            try:
                repo.finish_run(run_id, status, stats, error_message)
            except Exception:
                log.exception("falha ao gravar run_log")
            repo.close()
        summary = (f"run_id={run_id} status={status} ok={stats.tags_ok} "
                   f"failed={stats.tags_failed}/{stats.tags_total} "
                   f"battles={stats.battles_total} new={stats.new_battles_total}"
                   + (f"\n{error_message}" if error_message else ""))
        _log("run_end", run_id=run_id, status=status, ok=stats.tags_ok,
             failed=stats.tags_failed, error=error_message, faixas=stats.faixas or None)
        health.finish(exit_code, summary)
    return exit_code


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    sys.exit(run(Config.from_env()))


if __name__ == "__main__":
    main()
