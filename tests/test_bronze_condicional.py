"""Bronze só com batalha nova (issue #43): a regra de gravação e o que a coleta registra quando não grava."""
import json
from datetime import datetime, timedelta, timezone

from clash_royale_ingestion.api import FetchResult
from clash_royale_ingestion.config import Config
from clash_royale_ingestion.main import RunStats, _ingest, deve_gravar_no_bronze
from clash_royale_ingestion.repo import BattleStats, battle_stats

UTC = timezone.utc
AGORA = datetime.now(UTC)


def corpo(n, ultima_ha_h=1.0):
    t0 = AGORA - timedelta(hours=ultima_ha_h)
    return json.dumps([{"battleTime": (t0 - timedelta(minutes=10 * i)).strftime("%Y%m%dT%H%M%S.000Z")} for i in range(n)]).encode()


class Api:
    def __init__(self, corpos, erro=None):
        self.corpos, self.erro = corpos, erro

    def battlelog(self, tag):
        return FetchResult(None, self.erro, 5, None) if self.erro else FetchResult(200, None, 5, self.corpos[tag])


class Escritor:
    def __init__(self, falhar=False):
        self.nomes, self.falhar = [], falhar

    def write(self, nome, corpo_):
        if self.falhar:
            raise OSError("GCS fora do ar")
        self.nomes.append(nome)
        return f"gs://x/{nome}"


class Repo:
    def __init__(self, jogadores):
        self.jogadores, self.logs, self.marcados = jogadores, [], []

    def active_players(self):
        return self.jogadores

    def update_run_total(self, *_):
        pass

    def log_fetch(self, **campos):
        self.logs.append(campos)

    def mark_fetched(self, tag, *_):
        self.marcados.append(tag)


def rodar(jogadores, corpos, escritor, erro=None):
    repo, stats = Repo(jogadores), RunStats()
    cfg = Config(api_token="t", neon_dsn="d", gcs_bucket="b")
    _ingest(cfg, repo, "r", stats, writer=escritor, api=Api(corpos, erro))
    return repo, stats


def test_regra_de_gravacao():
    novas = BattleStats(30, 3, AGORA)
    assert deve_gravar_no_bronze(b"[...]", novas)
    assert not deve_gravar_no_bronze(b"[...]", BattleStats(30, 0, AGORA))     # igual à anterior
    assert not deve_gravar_no_bronze(b"[]", BattleStats(0, 0, None))           # log vazio: nada a guardar
    assert deve_gravar_no_bronze(b'{"reason":"x"}', None)                      # resposta estranha: único rastro
    assert not deve_gravar_no_bronze(None, None)                               # erro da API: não há corpo


def test_corpo_igual_ao_anterior_nao_vira_objeto_mas_a_consulta_e_registrada():
    ultima = battle_stats(corpo(5), None).latest                               # o jogador já tinha visto estas 5
    repo, stats = rodar([("#A", ultima)], {"#A": corpo(5)}, escritor := Escritor())
    assert escritor.nomes == []
    log = repo.logs[0]
    assert log["gcs_uri"] is None and log["error_class"] is None and log["new_battles_count"] == 0 and log["battles_count"] == 5
    assert repo.marcados == ["#A"] and stats.tags_ok == 1 and stats.tags_failed == 0


def test_batalha_nova_ou_primeira_consulta_com_batalhas_grava():
    antigo = AGORA - timedelta(days=1)
    repo, _ = rodar([("#A", antigo), ("#B", None)], {"#A": corpo(5), "#B": corpo(5)}, escritor := Escritor())
    assert len(escritor.nomes) == 2 and all(l["gcs_uri"] for l in repo.logs)


def test_jogador_sem_batalhas_nao_gera_objeto_a_cada_consulta():
    repo, stats = rodar([("#A", None)], {"#A": b"[]"}, escritor := Escritor())
    assert escritor.nomes == [] and stats.tags_ok == 1 and repo.logs[0]["gcs_uri"] is None


def test_falha_do_gcs_continua_sendo_storage_error_e_nao_marca_o_jogador_como_visto():
    repo, stats = rodar([("#A", None)], {"#A": corpo(5)}, Escritor(falhar=True))
    assert repo.logs[0]["error_class"] == "storage_error" and repo.marcados == [] and stats.tags_failed == 1


def test_resposta_estranha_e_gravada():
    repo, _ = rodar([("#A", None)], {"#A": b'{"reason":"notFound"}'}, escritor := Escritor())
    assert len(escritor.nomes) == 1
