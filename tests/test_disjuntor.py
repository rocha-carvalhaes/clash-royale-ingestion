"""Disjuntor da coleta (issue #63): a rodada para cedo quando a API do jogo está fora do ar."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from clash_royale_ingestion import main as main_mod
from clash_royale_ingestion.api import FetchResult
from clash_royale_ingestion.config import Config
from clash_royale_ingestion.disjuntor import Disjuntor
from clash_royale_ingestion.main import RunStats, _ingest, resumo_falhas, run

UTC = timezone.utc
AGORA = datetime.now(UTC)
CORPO = json.dumps([{"battleTime": (AGORA - timedelta(hours=1)).strftime("%Y%m%dT%H%M%S.000Z")}]).encode()


def _erro(codigo, classe):
    return FetchResult(codigo, classe, 5, None)


def _ok():
    return FetchResult(200, None, 5, CORPO)


class ApiScriptada:
    """Responde na ordem das consultas; `respostas` é uma lista de FetchResult."""

    def __init__(self, respostas):
        self.respostas, self.consultas = list(respostas), []

    def battlelog(self, tag):
        self.consultas.append(tag)
        return self.respostas[len(self.consultas) - 1]


class Escritor:
    def write(self, nome, corpo):
        return f"gs://teste/{nome}"


class RepoFalso:
    def __init__(self, jogadores, mais_cedo=None):
        self.jogadores, self.mais_cedo = jogadores, mais_cedo
        self.agendados, self.logs = {}, []

    def active_players(self):
        return self.jogadores

    def due_players(self, agora):
        return self.jogadores

    def schedule_states(self):
        return {}

    def set_schedule(self, tag, decisao):
        self.agendados[tag] = decisao

    def earliest_due(self):
        return self.mais_cedo

    def update_run_total(self, run_id, total):
        pass

    def log_fetch(self, **campos):
        self.logs.append(campos)

    def mark_fetched(self, tag, quando, ultima):
        pass


def cfg(tmp_path, modo="on", limite=5):
    return Config(api_token="t", neon_dsn="d", gcs_bucket="b", adaptive_mode=modo,
                  next_due_file=str(tmp_path / "vence"), api_outage_threshold=limite)


def jogadores(n):
    return [(f"#P{i}", None) for i in range(n)]


def test_unidade_abre_no_limite_e_zera_com_qualquer_outra_resposta():
    d = Disjuntor(3)
    assert [d.registrar("server_error"), d.registrar("timeout"), d.registrar(None)] == [False, False, False]
    assert d.seguidas == 0
    assert [d.registrar("network_error"), d.registrar("server_error"), d.registrar("server_error")] == [False, False, True]
    assert d.registrar(None) is True, "depois de aberto, fica aberto"


def test_erros_que_nao_sao_da_api_nao_contam():
    d = Disjuntor(2)
    for classe in ("not_found", "rate_limited", "storage_error", "forbidden", "http_418"):
        assert d.registrar(classe) is False and d.seguidas == 0


def test_limite_zero_desliga():
    d = Disjuntor(0)
    assert not any(d.registrar("server_error") for _ in range(50))


def test_rodada_para_cedo_na_queda_da_api_e_quem_ficou_de_fora_continua_vencido(tmp_path):
    proximo = AGORA - timedelta(minutes=1)
    repo = RepoFalso(jogadores(8), mais_cedo=proximo)
    api = ApiScriptada([_erro(503, "server_error")] * 5 + [_ok()] * 3)
    stats = RunStats()
    _ingest(cfg(tmp_path), repo, "r", stats, writer=Escritor(), api=api)
    assert api.consultas == ["#P0", "#P1", "#P2", "#P3", "#P4"], "as três últimas não foram nem consultadas"
    assert stats.api_fora and stats.nao_consultados == 3 and stats.tags_failed == 5
    assert stats.falhas_por_codigo == {"503": 5}
    assert set(repo.agendados) == {"#P0", "#P1", "#P2", "#P3", "#P4"}, "os que ficaram de fora não ganham novo agendamento"
    assert len(repo.logs) == 5
    assert (tmp_path / "vence").read_text() == proximo.isoformat(), "o vencimento é gravado mesmo com a rodada interrompida"


def test_uma_resposta_boa_no_meio_zera_a_contagem(tmp_path):
    repo = RepoFalso(jogadores(9))
    api = ApiScriptada([_erro(503, "server_error")] * 4 + [_ok()] + [_erro(503, "server_error")] * 4)
    stats = RunStats()
    _ingest(cfg(tmp_path), repo, "r", stats, writer=Escritor(), api=api)
    assert len(api.consultas) == 9 and not stats.api_fora and stats.tags_failed == 8 and stats.tags_ok == 1


@pytest.mark.parametrize("modo", ["off", "shadow"])
def test_fora_do_modo_on_a_coleta_continua_em_todos(tmp_path, modo):
    repo = RepoFalso(jogadores(8))
    api = ApiScriptada([_erro(503, "server_error")] * 8)
    stats = RunStats()
    _ingest(cfg(tmp_path, modo), repo, "r", stats, writer=Escritor(), api=api)
    assert len(api.consultas) == 8 and not stats.api_fora, "sem agendamento de 15 min, quem ficasse de fora esperaria um dia"


def test_404_em_sequencia_nao_abre_o_disjuntor(tmp_path):
    repo = RepoFalso(jogadores(8))
    api = ApiScriptada([_erro(404, "not_found")] * 8)
    stats = RunStats()
    _ingest(cfg(tmp_path), repo, "r", stats, writer=Escritor(), api=api)
    assert len(api.consultas) == 8 and not stats.api_fora and stats.falhas_por_codigo == {"404": 8}


def test_timeout_conta_com_o_nome_da_classe_no_resumo(tmp_path):
    repo = RepoFalso(jogadores(3))
    api = ApiScriptada([_erro(None, "timeout")] * 3)
    stats = RunStats()
    _ingest(cfg(tmp_path), repo, "r", stats, writer=Escritor(), api=api)
    assert stats.falhas_por_codigo == {"timeout": 3} and not stats.api_fora


def test_resumo_das_falhas():
    assert resumo_falhas(RunStats()) is None
    s = RunStats(tags_failed=36, falhas_por_codigo={"500": 1, "503": 35})
    assert resumo_falhas(s) == "36 falhas: 35×503, 1×500"
    s.api_fora, s.nao_consultados = True, 16
    assert resumo_falhas(s) == ("36 falhas: 35×503, 1×500; API do jogo fora do ar, rodada encerrada cedo "
                                "(16 jogador(es) ficam para a próxima rodada)")


def test_run_grava_o_resumo_no_run_log_e_continua_partial(tmp_path, monkeypatch):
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
            self.codigo = None

        def start(self):
            pass

        def finish(self, codigo, resumo):
            gravado["codigo"], gravado["resumo"] = codigo, resumo

    def ingerir(cfg_, repo, run_id, stats):
        stats.tags_total, stats.tags_failed, stats.falhas_por_codigo = 52, 36, {"503": 35, "500": 1}
        return None

    monkeypatch.setattr(main_mod, "Repo", RepoRun)
    monkeypatch.setattr(main_mod, "Healthcheck", Health)
    monkeypatch.setattr(main_mod, "_ingest", ingerir)
    assert run(cfg(tmp_path, "off")) == 1
    assert gravado["status"] == "partial" and gravado["error_message"] == "36 falhas: 35×503, 1×500"
    assert "36 falhas: 35×503, 1×500" in gravado["resumo"], "o mesmo resumo vai no ping do Healthchecks"


def test_config_do_limite(monkeypatch):
    for k, v in {"CLASH_ROYALE_API_TOKEN": "t", "NEON_DSN": "d", "GCS_BUCKET": "b"}.items():
        monkeypatch.setenv(k, v)
    assert Config.from_env().api_outage_threshold == 5
    monkeypatch.setenv("API_OUTAGE_THRESHOLD", "0")
    assert Config.from_env().api_outage_threshold == 0
    for ruim in ("-1", "muitos"):
        monkeypatch.setenv("API_OUTAGE_THRESHOLD", ruim)
        with pytest.raises(RuntimeError):
            Config.from_env()
