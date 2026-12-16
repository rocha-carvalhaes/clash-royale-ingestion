from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import psycopg

from .schedule import Agenda, Decisao


log = logging.getLogger("clash_royale_ingestion")

CONNECT_RETRY_DELAYS_S = (5, 15, 45)  # falhas de DNS/rede costumam ser momentâneas


def connect_with_retry(dsn: str, delays_s=CONNECT_RETRY_DELAYS_S, sleep=time.sleep,
                       connect=psycopg.connect) -> psycopg.Connection:
    for attempt, delay in enumerate((*delays_s, None), start=1):
        try:
            return connect(dsn, autocommit=True, connect_timeout=15)
        except psycopg.OperationalError as exc:
            if delay is None:
                raise
            log.warning("conexão com o banco falhou (tentativa %d), nova tentativa em %ds: %s",
                        attempt, delay, str(exc).splitlines()[0])
            sleep(delay)
    raise AssertionError("inalcançável")


class Repo:
    def __init__(self, dsn: str):
        self._conn = connect_with_retry(dsn)

    def active_players(self) -> list[tuple[str, datetime | None]]:
        """(tag, last_battle_at) de cada jogador ativo."""
        return self._conn.execute(
            "SELECT player_tag, last_battle_at FROM players_watchlist WHERE is_active ORDER BY player_tag"
        ).fetchall()

    def publishable_players(self) -> list[tuple[str, datetime | None]]:
        """Jogadores ativos cujo histórico vai para o bucket público (`publicar`). Os outros só são coletados (issue #65)."""
        return self._conn.execute(
            "SELECT player_tag, last_battle_at FROM players_watchlist WHERE is_active AND publicar ORDER BY player_tag"
        ).fetchall()

    def private_tags(self) -> set[str]:
        """Tags coletadas, mas que **não** se publicam (adversários semeados, issue #65)."""
        return {t for (t,) in self._conn.execute("SELECT player_tag FROM players_watchlist WHERE NOT publicar").fetchall()}

    def all_player_tags(self) -> set[str]:
        """Toda tag que já esteve na lista, ativa ou não."""
        return {t for (t,) in self._conn.execute("SELECT player_tag FROM players_watchlist").fetchall()}

    def is_published(self, tag: str) -> bool | None:
        """None se a tag não está na lista; senão, se o histórico dela é público."""
        linha = self._conn.execute("SELECT publicar FROM players_watchlist WHERE player_tag = %s", (tag,)).fetchone()
        return None if linha is None else bool(linha[0])

    def set_published(self, tag: str, publicar: bool) -> None:
        self._conn.execute("UPDATE players_watchlist SET publicar = %s WHERE player_tag = %s", (publicar, tag))

    def seed_private_players(self, adversarios: dict[str, datetime | None], origem: str) -> int:
        """Insere adversários só para coleta (`publicar = false`), com a data do último confronto.

        Quem já está na lista não muda, exceto um adversário semeado que saiu por causa do teto: ele volta (e `ultimo_confronto`
        avança). Quem saiu por pedido de remoção, ou já é um jogador público, nunca é tocado. Devolve quantos são novos na lista.
        """
        antes = len(self.all_player_tags())
        with self._conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO players_watchlist (player_tag, publicar, origem, ultimo_confronto) VALUES (%s, false, %s, %s)
                   ON CONFLICT (player_tag) DO UPDATE SET
                       ultimo_confronto = GREATEST(players_watchlist.ultimo_confronto, EXCLUDED.ultimo_confronto),
                       is_active = CASE WHEN players_watchlist.motivo_saida = 'teto' THEN true ELSE players_watchlist.is_active END,
                       motivo_saida = CASE WHEN players_watchlist.motivo_saida = 'teto' THEN NULL ELSE players_watchlist.motivo_saida END
                   WHERE players_watchlist.origem LIKE 'adversario:%%' AND NOT players_watchlist.publicar""",
                [(t, origem, quando) for t, quando in adversarios.items()],
            )
        return len(self.all_player_tags()) - antes

    def origin_players(self) -> set[str]:
        """Jogadores ativos marcados para semear os adversários das batalhas novas (`semear_adversarios`)."""
        return {t for (t,) in self._conn.execute(
            "SELECT player_tag FROM players_watchlist WHERE is_active AND semear_adversarios").fetchall()}

    def active_seeded(self) -> list[tuple[str, datetime]]:
        """(tag, quando saiu da fila de relevância) dos adversários semeados ainda ativos: `ultimo_confronto` ou, sem ele, a entrada."""
        return self._conn.execute(
            """SELECT player_tag, coalesce(ultimo_confronto, added_at) FROM players_watchlist
               WHERE is_active AND NOT publicar AND origem LIKE 'adversario:%'"""
        ).fetchall()

    def deactivate(self, tags: list[str], motivo: str) -> None:
        """Para de coletar (o histórico fica no bronze) e registra o motivo da saída."""
        with self._conn.cursor() as cur:
            cur.executemany("UPDATE players_watchlist SET is_active = false, motivo_saida = %s WHERE player_tag = %s",
                            [(motivo, t) for t in tags])

    def player_state(self, tag: str) -> bool | None:
        """None se a tag não está na lista; senão, se está ativa."""
        linha = self._conn.execute("SELECT is_active FROM players_watchlist WHERE player_tag = %s", (tag,)).fetchone()
        return None if linha is None else bool(linha[0])

    def add_player(self, tag: str) -> None:
        """Põe o jogador na lista (ou o reativa) **e publica o histórico dele**: quem chega aqui pediu a própria tag.

        Sem `next_fetch_at`, ele vence na próxima coleta."""
        self._conn.execute(
            """INSERT INTO players_watchlist (player_tag) VALUES (%s)
               ON CONFLICT (player_tag) DO UPDATE SET is_active = true, publicar = true, motivo_saida = NULL""",
            (tag,),
        )

    def due_players(self, now: datetime) -> list[tuple[str, datetime | None]]:
        """(tag, last_battle_at) de quem venceu: sem agendamento ainda (jogador novo) ou com `next_fetch_at` passado."""
        return self._conn.execute(
            """SELECT player_tag, last_battle_at FROM players_watchlist
               WHERE is_active AND (next_fetch_at IS NULL OR next_fetch_at <= %s)
               ORDER BY next_fetch_at NULLS FIRST, player_tag""",
            (now,),
        ).fetchall()

    def schedule_states(self) -> dict[str, Agenda]:
        """O que a regra de agendamento lembra de cada jogador ativo."""
        linhas = self._conn.execute(
            """SELECT player_tag, poll_interval_s, no_gap_streak, dormant_since, poll_failures
               FROM players_watchlist WHERE is_active"""
        ).fetchall()
        return {
            tag: Agenda(
                intervalo=timedelta(seconds=iv) if iv else None,
                sem_lacuna=semlac if semlac is not None else Agenda().sem_lacuna,
                dormente_desde=dormente,
                falhas=falhas or 0,
            )
            for tag, iv, semlac, dormente, falhas in linhas
        }

    def set_schedule(self, tag: str, decisao: Decisao) -> None:
        self._conn.execute(
            """UPDATE players_watchlist
               SET next_fetch_at = %s, poll_interval_s = %s, no_gap_streak = %s,
                   dormant_since = %s, poll_failures = %s
               WHERE player_tag = %s""",
            (decisao.proximo, int(decisao.intervalo.total_seconds()), decisao.agenda.sem_lacuna,
             decisao.agenda.dormente_desde, decisao.agenda.falhas, tag),
        )

    def earliest_due(self) -> datetime | None:
        """Quando vence o primeiro jogador ativo; agora, se algum ainda não tem agendamento."""
        linha = self._conn.execute(
            """SELECT CASE WHEN count(*) FILTER (WHERE next_fetch_at IS NULL) > 0 THEN now()
                           ELSE min(next_fetch_at) END
               FROM players_watchlist WHERE is_active"""
        ).fetchone()
        return linha[0] if linha else None

    def log_fetch(self, *, fetch_id: UUID, endpoint: str, subject_tag: str | None, run_id: str,
                  requested_at: datetime, status_code: int | None, error_class: str | None,
                  latency_ms: int, bytes_: int | None, gcs_uri: str | None,
                  battles_count: int | None = None, new_battles_count: int | None = None,
                  gap_suspected: bool | None = None) -> None:
        colunas = ["fetch_id", "endpoint", "subject_tag", "run_id", "requested_at", "status_code", "error_class",
                   "latency_ms", "bytes", "gcs_uri", "battles_count", "new_battles_count"]
        valores = [fetch_id, endpoint, subject_tag, run_id, requested_at, status_code, error_class,
                   latency_ms, bytes_, gcs_uri, battles_count, new_battles_count]
        if gap_suspected is not None:  # só com a coleta adaptativa ligada (coluna nova do schema)
            colunas.append("gap_suspected")
            valores.append(gap_suspected)
        self._conn.execute(
            f"INSERT INTO fetch_log ({', '.join(colunas)}) VALUES ({', '.join(['%s'] * len(colunas))})",
            valores,
        )

    def mark_fetched(self, tag: str, fetched_at: datetime, last_battle_at: datetime | None) -> None:
        self._conn.execute(
            """UPDATE players_watchlist
               SET last_fetched_at = %s,
                   last_battle_at = GREATEST(last_battle_at, %s)
               WHERE player_tag = %s""",
            (fetched_at, last_battle_at, tag),
        )

    def start_run(self, run_id: str, host: str) -> None:
        self._conn.execute(
            "INSERT INTO run_log (run_id, started_at, status, host) VALUES (%s, now(), 'running', %s)",
            (run_id, host),
        )

    def update_run_total(self, run_id: str, tags_total: int) -> None:
        self._conn.execute("UPDATE run_log SET tags_total = %s WHERE run_id = %s", (tags_total, run_id))

    def finish_run(self, run_id: str, status: str, stats, error_message: str | None) -> None:
        """stats: RunStats (main.py)."""
        self._conn.execute(
            """UPDATE run_log
               SET finished_at = now(), status = %s, tags_ok = %s, tags_failed = %s,
                   bytes_total = %s, battles_total = %s, new_battles_total = %s,
                   error_message = %s
               WHERE run_id = %s""",
            (status, stats.tags_ok, stats.tags_failed, stats.bytes_total,
             stats.battles_total, stats.new_battles_total, error_message, run_id),
        )

    def start_publish(self, run_id: str, players_total: int, full_run: bool = True) -> None:
        """`full_run`: a rodada cobre todos os jogadores ativos (falso em `publish --tags`, que cobre só alguns)."""
        self._conn.execute(
            """INSERT INTO publish_log (run_id, started_at, status, players_total, full_run)
               VALUES (%s, now(), 'running', %s, %s)""",
            (run_id, players_total, full_run),
        )

    def finish_publish(self, run_id: str, status: str, players_ok: int, players_failed: int,
                       new_battles_total: int, bytes_total: int, error_message: str | None,
                       metadata_files: int = 0) -> None:
        self._conn.execute(
            """UPDATE publish_log
               SET finished_at = now(), status = %s, players_ok = %s, players_failed = %s,
                   new_battles_total = %s, bytes_total = %s, error_message = %s, metadata_files = %s
               WHERE run_id = %s""",
            (status, players_ok, players_failed, new_battles_total, bytes_total, error_message, metadata_files, run_id),
        )

    def player_freshness(self) -> dict:
        """De quando são os dados de cada jogador ativo já consultado (para o JSON público): tag normalizada → Frescor."""
        from .publish import Frescor

        base = """SELECT w.player_tag, w.last_fetched_at, w.last_battle_at, {gap}
                  FROM players_watchlist w {junta}
                  WHERE w.is_active AND w.last_fetched_at IS NOT NULL"""
        try:
            linhas = self._conn.execute(base.format(
                gap="coalesce(f.gap_suspected, false)",
                junta="""LEFT JOIN LATERAL (
                           SELECT gap_suspected FROM fetch_log f
                           WHERE f.subject_tag = w.player_tag AND f.endpoint = 'battlelog' AND f.error_class IS NULL
                           ORDER BY requested_at DESC LIMIT 1) f ON true""")).fetchall()
        except psycopg.errors.UndefinedColumn:  # schema da coleta adaptativa ainda não aplicado: sem sinal de lacuna
            linhas = self._conn.execute(base.format(gap="false", junta="")).fetchall()
        return {tag: Frescor(coletado, ultima, bool(lacuna)) for tag, coletado, ultima, lacuna in linhas}

    def start_verify(self, run_id: str, players_total: int) -> None:
        self._conn.execute(
            "INSERT INTO verify_log (run_id, started_at, status, players_total) VALUES (%s, now(), 'running', %s)",
            (run_id, players_total),
        )

    def finish_verify(self, run_id: str, status: str, players_total: int, players_with_missing: int,
                      battles_missing: int, battles_extra: int, error_message: str | None) -> None:
        self._conn.execute(
            """UPDATE verify_log
               SET finished_at = now(), status = %s, players_total = %s, players_with_missing = %s,
                   battles_missing = %s, battles_extra = %s, error_message = %s
               WHERE run_id = %s""",
            (status, players_total, players_with_missing, battles_missing, battles_extra, error_message, run_id),
        )

    def last_full_publish_at(self) -> datetime | None:
        """Início da última rodada de publicação que cobriu todos os jogadores e terminou com sucesso.
        Linhas antigas (sem `full_run`) eram todas rodadas completas."""
        linha = self._conn.execute(
            "SELECT max(started_at) FROM publish_log WHERE status = 'success' AND coalesce(full_run, true)"
        ).fetchone()
        return linha[0] if linha else None

    def close(self) -> None:
        self._conn.close()


@dataclass(frozen=True)
class BattleStats:
    count: int
    new_count: int                 # batalhas mais recentes que o last_battle_at anterior
    latest: datetime | None


def _battle_times(body: bytes) -> list[datetime] | None:
    """Horário de cada batalha do corpo; None se o corpo não for uma lista de batalhas."""
    try:
        battles = json.loads(body)
        if not isinstance(battles, list):
            return None
        return [datetime.strptime(b["battleTime"], "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=timezone.utc)
                for b in battles if isinstance(b, dict) and "battleTime" in b]
    except (ValueError, TypeError, KeyError):
        return None


def battle_times(body: bytes) -> list[datetime] | None:
    """Horário das batalhas do corpo, para a regra de agendamento (`schedule.py`). Só leitura."""
    return _battle_times(body)


def battle_stats(body: bytes, since: datetime | None) -> BattleStats | None:
    """Conta batalhas do corpo (battleTime no formato 20240101T120000.000Z). Só leitura, não altera o bruto.

    None se o corpo não for uma lista de batalhas.
    """
    times = _battle_times(body)
    if times is None:
        return None
    new = [t for t in times if since is None or t > since]
    return BattleStats(len(json.loads(body)), len(new), max(times) if times else None)
