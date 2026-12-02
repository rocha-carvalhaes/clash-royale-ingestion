"""Coleta adaptativa na orquestração (issue #42): os três modos, a lacuna, a falha e o arquivo de vencimento."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from clash_royale_ingestion import main as main_mod
from clash_royale_ingestion.api import FetchResult
from clash_royale_ingestion.config import Config
from clash_royale_ingestion.main import RunStats, _ingest, gravar_vencimento, run, vencimento_chegou
from clash_royale_ingestion.schedule import Agenda

UTC = timezone.utc
AGORA = datetime.now(UTC)


def corpo(n, ultima_ha_h=1.0, passo_min=10):
    """Corpo da API com `n` batalhas, a mais recente há `ultima_ha_h` horas."""
    t0 = AGORA - timedelta(hours=ultima_ha_h)
    return json.dumps([{"battleTime": (t0 - timedelta(minutes=passo_min * i)).strftime("%Y%m%dT%H%M%S.000Z")} for i in range(n)]).encode()


class FakeApi:
    def __init__(self, corpos, erro=None):
        self.corpos, self.erro, self.consultas = corpos, erro, []

    def battlelog(self, tag):
        self.consultas.append(tag)
        if self.erro:
            return FetchResult(None, self.erro, 5, None)
        return FetchResult(200, None, 5, self.corpos[tag])


class FakeWriter:
    def write(self, nome, corpo):
        return f"gs://teste/{nome}"


class FakeRepo:
    def __init__(self, jogadores, vencidos=None, agendas=None, mais_cedo=None):
        self.jogadores, self.vencidos = jogadores, vencidos if vencidos is not None else jogadores
        self.agendas, self.mais_cedo = agendas or {}, mais_cedo
        self.agendados, self.logs, self.marcados = {}, [], []

    def active_players(self):
        return self.jogadores

    def due_players(self, agora):
        return self.vencidos

    def schedule_states(self):
        return self.agendas

    def set_schedule(self, tag, decisao):
        self.agendados[tag] = decisao

    def earliest_due(self):
        return self.mais_cedo

    def update_run_total(self, run_id, total):
        self.total = total

    def log_fetch(self, **campos):
        self.logs.append(campos)

    def mark_fetched(self, tag, quando, ultima):
        self.marcados.append(tag)


def cfg(tmp_path, modo):
    return Config(api_token="t", neon_dsn="d", gcs_bucket="b", adaptive_mode=modo, next_due_file=str(tmp_path / "vence"))


TRES = [("#A", None), ("#B", AGORA - timedelta(hours=2)), ("#C", AGORA - timedelta(days=1))]
CORPOS = {"#A": corpo(5), "#B": corpo(5), "#C": corpo(5)}


def test_modo_off_consulta_todos_e_nao_mexe_no_agendamento(tmp_path):
    repo, api = FakeRepo(TRES, vencidos=[TRES[0]]), FakeApi(CORPOS)
    _ingest(cfg(tmp_path, "off"), repo, "r", RunStats(), writer=FakeWriter(), api=api)
    assert api.consultas == ["#A", "#B", "#C"]
    assert repo.agendados == {} and all(l["gap_suspected"] is None for l in repo.logs)
    assert not (tmp_path / "vence").exists()


def test_modo_sombra_consulta_todos_mas_calcula_e_grava_o_agendamento(tmp_path):
    repo, api, stats = FakeRepo(TRES, vencidos=[TRES[0]]), FakeApi(CORPOS), RunStats()
    _ingest(cfg(tmp_path, "shadow"), repo, "r", stats, writer=FakeWriter(), api=api)
    assert api.consultas == ["#A", "#B", "#C"]
    assert set(repo.agendados) == {"#A", "#B", "#C"}
    assert all(d.proximo > AGORA for d in repo.agendados.values())
    assert stats.faixas == {"novo": 1, "ativo": 2}
    assert not (tmp_path / "vence").exists(), "na sombra o cron continua diário: sem arquivo de vencimento"


def test_modo_on_consulta_so_quem_venceu_e_grava_o_proximo_vencimento(tmp_path):
    proximo = AGORA + timedelta(minutes=47)
    repo, api = FakeRepo(TRES, vencidos=[TRES[1]], mais_cedo=proximo), FakeApi(CORPOS)
    stats = RunStats()
    _ingest(cfg(tmp_path, "on"), repo, "r", stats, writer=FakeWriter(), api=api)
    assert api.consultas == ["#B"] and stats.tags_total == 1
    assert (tmp_path / "vence").read_text() == proximo.isoformat()


def test_lacuna_suspeita_vai_para_o_fetch_log_e_pede_15_minutos(tmp_path):
    # 30 batalhas, todas mais novas que a última vista (há 2 dias): o jogador passou das 30 entre as consultas
    repo = FakeRepo([("#B", AGORA - timedelta(days=2))])
    _ingest(cfg(tmp_path, "shadow"), repo, "r", RunStats(), writer=FakeWriter(), api=FakeApi({"#B": corpo(30, 0.2, 3)}))
    assert repo.logs[0]["gap_suspected"] is True
    d = repo.agendados["#B"]
    assert d.lacuna and d.intervalo == timedelta(minutes=15)


def test_falha_da_api_reagenda_mais_cedo_e_nao_marca_lacuna(tmp_path):
    repo = FakeRepo([("#B", AGORA - timedelta(hours=1))], agendas={"#B": Agenda(falhas=1)})
    stats = RunStats()
    _ingest(cfg(tmp_path, "shadow"), repo, "r", stats, writer=FakeWriter(), api=FakeApi({}, erro="server_error"))
    d = repo.agendados["#B"]
    assert d.faixa == "falha" and d.intervalo == timedelta(minutes=30) and d.agenda.falhas == 2
    assert repo.logs[0]["gap_suspected"] is False and stats.tags_failed == 1


def test_corpo_que_nao_e_lista_de_batalhas_conta_como_falha_de_agendamento(tmp_path):
    repo = FakeRepo([("#B", None)])
    _ingest(cfg(tmp_path, "shadow"), repo, "r", RunStats(), writer=FakeWriter(), api=FakeApi({"#B": b'{"reason":"x"}'}))
    assert repo.agendados["#B"].faixa == "falha"


def test_arquivo_de_vencimento(tmp_path):
    arquivo = str(tmp_path / "vence")
    assert vencimento_chegou(arquivo, AGORA)                                  # sem arquivo: roda
    gravar_vencimento(arquivo, AGORA + timedelta(minutes=30))
    assert not vencimento_chegou(arquivo, AGORA) and vencimento_chegou(arquivo, AGORA + timedelta(minutes=31))
    (tmp_path / "vence").write_text("lixo")
    assert vencimento_chegou(arquivo, AGORA)                                  # conteúdo estranho: roda
    gravar_vencimento(arquivo, None)
    assert not (tmp_path / "vence").exists()
    gravar_vencimento(str(tmp_path / "pasta" / "nao-existe" / "x"), AGORA)    # erro de escrita nunca é fatal


def test_run_no_modo_on_sai_sem_acordar_o_banco_se_nada_venceu(tmp_path, monkeypatch):
    gravar_vencimento(str(tmp_path / "vence"), datetime.now(UTC) + timedelta(hours=1))

    def nao_deve_abrir(*a, **k):
        raise AssertionError("acordou o banco sem necessidade")

    monkeypatch.setattr(main_mod, "Repo", nao_deve_abrir)
    monkeypatch.setattr(main_mod, "Healthcheck", nao_deve_abrir)
    assert run(cfg(tmp_path, "on")) == 0


def test_config_valida_o_modo(monkeypatch):
    for k, v in {"CLASH_ROYALE_API_TOKEN": "t", "NEON_DSN": "d", "GCS_BUCKET": "b"}.items():
        monkeypatch.setenv(k, v)
    assert Config.from_env().adaptive_mode == "off"
    monkeypatch.setenv("ADAPTIVE_MODE", " Shadow ")
    assert Config.from_env().adaptive_mode == "shadow"
    monkeypatch.setenv("ADAPTIVE_MODE", "talvez")
    with pytest.raises(RuntimeError):
        Config.from_env()
