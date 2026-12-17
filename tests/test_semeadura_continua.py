"""Semeadura contínua de adversários na coleta (issue #65) e alerta de rodada lenta."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from clash_royale_ingestion import main as main_mod
from clash_royale_ingestion.api import FetchResult
from clash_royale_ingestion.config import Config
from clash_royale_ingestion.main import RunStats, _ingest, run

UTC = timezone.utc
AGORA = datetime.now(UTC).replace(microsecond=0)
ORIGEM = "#2Q0YUJ09R"


def stamp(dt):
    return dt.strftime("%Y%m%dT%H%M%S.000Z")


def batalha(minutos_atras, adversarios, eu=ORIGEM):
    return {"battleTime": stamp(AGORA - timedelta(minutes=minutos_atras)),
            "team": [{"tag": eu}], "opponent": [{"tag": t} for t in adversarios]}


def corpo(*batalhas):
    return json.dumps(list(batalhas)).encode()


class Api:
    def __init__(self, corpos):
        self.corpos = corpos

    def battlelog(self, tag):
        return FetchResult(200, None, 5, self.corpos[tag])


class Escritor:
    def write(self, nome, corpo):
        return f"gs://teste/{nome}"


class Repo:
    def __init__(self, jogadores, origens=(), ativos_semeados=()):
        self.jogadores, self.origens, self.ativos_semeados = jogadores, set(origens), list(ativos_semeados)
        self.semeados, self.desativados, self.consultou_origens = None, None, False
        self.quebrar_semeadura = False

    def active_players(self):
        return self.jogadores

    def schedule_states(self):
        return {}

    def update_run_total(self, *a):
        pass

    def set_schedule(self, *a):
        pass

    def log_fetch(self, **c):
        pass

    def mark_fetched(self, *a):
        pass

    def origin_players(self):
        self.consultou_origens = True
        return self.origens

    def seed_private_players(self, adversarios, origem):
        if self.quebrar_semeadura:
            raise OSError("banco fora do ar")
        self.semeados = (dict(adversarios), origem)
        return len(adversarios)

    def active_seeded(self):
        return self.ativos_semeados

    def deactivate(self, tags, motivo):
        self.desativados = (list(tags), motivo)


def cfg(**extra):
    return Config(api_token="t", neon_dsn="d", gcs_bucket="b", seed_opponents=True, **extra)


def test_origem_semeia_os_adversarios_das_batalhas_novas_como_privados():
    anterior = AGORA - timedelta(minutes=30)       # só o que veio depois disso é novo
    repo = Repo([(ORIGEM, anterior), ("#AMIGO", None)], origens={ORIGEM})
    api = Api({ORIGEM: corpo(batalha(5, ["#GRC"]), batalha(10, ["#QJU"]), batalha(60, ["#VELHO"])),
               "#AMIGO": corpo(batalha(5, ["#NAOSEMEIA"], eu="#AMIGO"))})
    stats = RunStats()
    _ingest(cfg(), repo, "r", stats, writer=Escritor(), api=api)
    adversarios, origem = repo.semeados
    assert set(adversarios) == {"#GRC", "#QJU"}, "sem a batalha antiga e sem os adversários de quem não é origem"
    assert origem == f"adversario:{ORIGEM}" and stats.semeados_novos == 2


def test_com_a_semeadura_desligada_nada_acontece():
    repo = Repo([(ORIGEM, None)], origens={ORIGEM})
    _ingest(Config(api_token="t", neon_dsn="d", gcs_bucket="b"), repo, "r", RunStats(), writer=Escritor(),
            api=Api({ORIGEM: corpo(batalha(5, ["#GRC"]))}))
    assert not repo.consultou_origens and repo.semeados is None


def test_acima_do_teto_saem_os_enfrentados_ha_mais_tempo():
    ativos = [(f"#A{i}", AGORA - timedelta(days=i)) for i in range(1, 6)]   # #A5 é o mais antigo
    repo = Repo([(ORIGEM, None)], origens={ORIGEM}, ativos_semeados=ativos)
    stats = RunStats()
    _ingest(cfg(opponent_cap=3), repo, "r", stats, writer=Escritor(), api=Api({ORIGEM: corpo(batalha(5, ["#GRC"]))}))
    assert repo.desativados == (["#A5", "#A4"], "teto") and stats.saidos_pelo_teto == 2


def test_falha_ao_semear_nao_derruba_a_coleta():
    repo = Repo([(ORIGEM, None)], origens={ORIGEM})
    repo.quebrar_semeadura = True
    stats = RunStats()
    assert _ingest(cfg(), repo, "r", stats, writer=Escritor(), api=Api({ORIGEM: corpo(batalha(5, ["#GRC"]))})) is None
    assert stats.tags_ok == 1 and stats.semeados_novos == 0


def test_config_dos_novos_parametros(monkeypatch):
    for k, v in {"CLASH_ROYALE_API_TOKEN": "t", "NEON_DSN": "d", "GCS_BUCKET": "b"}.items():
        monkeypatch.setenv(k, v)
    c = Config.from_env()
    assert (c.seed_opponents, c.opponent_cap, c.run_slow_seconds) == (False, 1000, 720)
    monkeypatch.setenv("SEED_OPPONENTS", "on")
    monkeypatch.setenv("TETO_ADVERSARIOS", "1500")
    monkeypatch.setenv("RUN_SLOW_SECONDS", "0")
    c = Config.from_env()
    assert (c.seed_opponents, c.opponent_cap, c.run_slow_seconds) == (True, 1500, 0)
    for nome, ruim in (("TETO_ADVERSARIOS", "0"), ("TETO_ADVERSARIOS", "muitos"), ("RUN_SLOW_SECONDS", "-1")):
        monkeypatch.setenv(nome, ruim)
        with pytest.raises(RuntimeError):
            Config.from_env()
        monkeypatch.delenv(nome)


# ---- alerta de rodada lenta -------------------------------------------------

def _run_com(monkeypatch, segundos, cfg_, fatal=None):
    gravado = {}

    class RepoRun:
        def __init__(self, dsn):
            pass

        def start_run(self, *a):
            pass

        def finish_run(self, run_id, status, stats, error_message):
            gravado.update(status=status, error_message=error_message)

        def close(self):
            pass

    class Health:
        def __init__(self, url):
            pass

        def start(self):
            pass

        def finish(self, codigo, resumo):
            gravado["codigo"] = codigo

    def ingerir(c, r, run_id, stats):
        stats.tags_total, stats.tags_ok = 1620, 1620
        return fatal

    tempos = iter([0.0, float(segundos)])
    monkeypatch.setattr(main_mod, "Repo", RepoRun)
    monkeypatch.setattr(main_mod, "Healthcheck", Health)
    monkeypatch.setattr(main_mod, "_ingest", ingerir)
    monkeypatch.setattr(main_mod, "time", SimpleNamespace(monotonic=lambda: next(tempos)))
    gravado["retorno"] = run(cfg_)
    return gravado


def test_rodada_lenta_vira_partial_com_mensagem_e_aciona_o_healthchecks(monkeypatch):
    g = _run_com(monkeypatch, 800, Config(api_token="t", neon_dsn="d", gcs_bucket="b"))
    assert g["status"] == "partial" and g["retorno"] == 1 and g["codigo"] == 1
    assert g["error_message"] == "rodada lenta: 13.3 min para 1620 jogadores (limite 12 min)"


def test_rodada_dentro_do_limite_nao_alerta(monkeypatch):
    g = _run_com(monkeypatch, 719, Config(api_token="t", neon_dsn="d", gcs_bucket="b"))
    assert g["status"] == "success" and g["retorno"] == 0 and g["error_message"] is None


def test_alerta_desligado_e_erro_fatal_nao_ganham_a_mensagem_de_lentidao(monkeypatch):
    assert _run_com(monkeypatch, 5000, Config(api_token="t", neon_dsn="d", gcs_bucket="b", run_slow_seconds=0))["status"] == "success"
    g = _run_com(monkeypatch, 5000, Config(api_token="t", neon_dsn="d", gcs_bucket="b"), fatal="403: IP fora")
    assert g["status"] == "fatal" and g["error_message"] == "403: IP fora"
