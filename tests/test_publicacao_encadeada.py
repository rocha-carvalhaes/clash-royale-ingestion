"""Publicação encadeada e metadados de atualidade no jogador/<TAG>.json (issue #44)."""
import gzip
import json
from datetime import datetime, timedelta, timezone

import pytest

from clash_royale_ingestion.api import FetchResult
from clash_royale_ingestion.config import Config
from clash_royale_ingestion.main import RunStats, _ingest, _publicar_apos_coleta
from clash_royale_ingestion.publish import (
    BASE_BRONZE, ColetaFeita, Frescor, objeto_nome, objeto_publico, publicar, publicar_coletados, publicar_metadados,
)
from clash_royale_ingestion.pseudonym import Pseudonymizer
from clash_royale_ingestion.stores import MemoryStore

UTC = timezone.utc
IDENT = Pseudonymizer("segredo-de-teste-0123456789")
T = datetime(2026, 12, 2, 20, 0, 5, 123456, tzinfo=UTC)


def _batalha(tempo, eu="#P0Y", nome="Nome Real"):
    return {"type": "trail", "battleTime": tempo,
            "team": [{"tag": eu, "name": nome, "crowns": 1, "startingTrophies": 5000, "trophyChange": 30,
                      "cards": [{"id": 1, "name": "c1", "level": 14}]}],
            "opponent": [{"tag": "#L2C", "name": "Adversario", "crowns": 0, "startingTrophies": 4900,
                          "trophyChange": -30, "cards": [{"id": 2, "name": "c2", "level": 14}]}]}


def _coleta(loja, dia, hora, tag, batalhas):
    loja.put(f"{BASE_BRONZE}dt={dia}/hr={hora}/tag={tag}/a.json.gz", gzip.compress(json.dumps(batalhas).encode()))


def _json(publico, tag):
    return json.loads(publico.objetos[objeto_nome(tag)][0])


# ---- o JSON público ----

def test_json_traz_o_nome_e_de_quando_sao_os_dados():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-12-02", "20", "P0Y", [_batalha("20261202T193000.000Z"), _batalha("20261202T190000.000Z")])
    ultima = datetime(2026, 12, 2, 19, 30, tzinfo=UTC)
    publicar(bronze, publico, ["#P0Y"], IDENT, frescores={"#P0Y": Frescor(T, ultima, gap_suspected=True)})
    assert _json(publico, "#P0Y") == {
        "name": "Nome Real", "collected_at": "2026-12-02T20:00:05Z", "last_battle_at": "2026-12-02T19:30:00Z",
        "battles": 2, "gap_suspected": True,
    }
    assert publico.objetos[objeto_nome("#P0Y")][1] == {}  # sem metadado de objeto; o cache vem do `write`


def test_json_so_e_regravado_quando_muda():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-12-02", "20", "P0Y", [_batalha("20261202T193000.000Z")])
    f = {"#P0Y": Frescor(T, datetime(2026, 12, 2, 19, 30, tzinfo=UTC))}
    publicar(bronze, publico, ["#P0Y"], IDENT, frescores=f)
    escritas = publico.escritas.count(objeto_nome("#P0Y"))
    publicar(bronze, publico, ["#P0Y"], IDENT, frescores=f)                                   # mesmo instante: nada a gravar
    assert publico.escritas.count(objeto_nome("#P0Y")) == escritas
    f2 = {"#P0Y": Frescor(T + timedelta(hours=1), datetime(2026, 12, 2, 19, 30, tzinfo=UTC))}
    publicar(bronze, publico, ["#P0Y"], IDENT, frescores=f2)                                  # nova consulta: regrava
    assert publico.escritas.count(objeto_nome("#P0Y")) == escritas + 1
    assert _json(publico, "#P0Y")["collected_at"] == "2026-12-02T21:00:05Z"


def test_microssegundos_nao_forcam_regravacao():
    publico = MemoryStore()
    publico.put(objeto_nome("#P0Y"), json.dumps({"name": "Ana"}).encode())
    assert publicar_metadados(publico, "#P0Y", Frescor(T))
    assert not publicar_metadados(publico, "#P0Y", Frescor(T.replace(microsecond=999)))


def test_arquivo_antigo_so_com_o_nome_ganha_os_campos_novos_e_o_nome_continua():
    publico = MemoryStore()
    publico.put(objeto_nome("#P0Y"), json.dumps({"name": "Ana"}).encode())
    assert publicar_metadados(publico, "#P0Y", Frescor(T, None, False))
    assert _json(publico, "#P0Y") == {"name": "Ana", "collected_at": "2026-12-02T20:00:05Z", "last_battle_at": None,
                                      "battles": None, "gap_suspected": False}


def test_rodada_sem_frescor_nao_apaga_o_que_o_arquivo_ja_tinha():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-12-02", "20", "P0Y", [_batalha("20261202T193000.000Z")])
    publicar(bronze, publico, ["#P0Y"], IDENT, frescores={"#P0Y": Frescor(T, None, True)})
    antes = _json(publico, "#P0Y")
    publicar(bronze, publico, ["#P0Y"], IDENT)                                                # sem frescores
    assert _json(publico, "#P0Y") == antes


def test_jogador_sem_nome_conhecido_continua_sem_arquivo():
    publico = MemoryStore()
    assert not publicar_metadados(publico, "#P0Y", Frescor(T))
    assert objeto_nome("#P0Y") not in publico.objetos


# ---- publicação encadeada ----

def test_so_metadados_nao_le_o_csv_nem_o_bronze_e_mantem_nome_e_batalhas():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-12-02", "06", "P0Y", [_batalha("20261202T050000.000Z")])
    publicar(bronze, publico, ["#P0Y"], IDENT, frescores={"#P0Y": Frescor(T, datetime(2026, 12, 2, 5, tzinfo=UTC))})
    publico.falhar_na_leitura.add(objeto_publico("#P0Y"))        # ler o CSV agora seria um erro
    bronze.falhar_na_leitura.update(bronze.objetos)
    assert publicar_metadados(publico, "#P0Y", Frescor(T + timedelta(hours=1), datetime(2026, 12, 2, 5, tzinfo=UTC)))
    j = _json(publico, "#P0Y")
    assert j["name"] == "Nome Real" and j["battles"] == 1 and j["collected_at"] == "2026-12-02T21:00:05Z"


def test_coletados_com_novas_passam_pelo_csv_e_sem_novas_so_pelo_json():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-12-02", "06", "A", [_batalha("20261202T050000.000Z", eu="#A", nome="Ana")])
    _coleta(bronze, "2026-12-02", "06", "B", [_batalha("20261202T040000.000Z", eu="#B", nome="Beto")])
    publicar(bronze, publico, ["#A", "#B"], IDENT, frescores={"#A": Frescor(T), "#B": Frescor(T)})
    agora = datetime.now(UTC)
    _coleta(bronze, agora.strftime("%Y-%m-%d"), agora.strftime("%H"), "A", [_batalha(agora.strftime("%Y%m%dT%H%M%S.000Z"), eu="#A", nome="Ana")])
    csv_b = publico.objetos[objeto_publico("#B")]
    coletas = {"#A": ColetaFeita(Frescor(agora, agora), novas=1), "#B": ColetaFeita(Frescor(agora, None), novas=0)}
    resumo = publicar_coletados(bronze, publico, coletas, IDENT)
    por_tag = {j.tag: j for j in resumo.jogadores}
    assert not resumo.falhas and por_tag["#A"].gravou and por_tag["#A"].novas == 1       # CSV novo
    assert por_tag["#B"].json_gravou and not por_tag["#B"].gravou                          # só o JSON
    assert publico.objetos[objeto_publico("#B")] == csv_b                                  # o CSV de B nem foi tocado
    assert _json(publico, "#A")["battles"] == 2 and _json(publico, "#B")["name"] == "Beto"


def test_falha_de_um_jogador_nao_impede_os_outros_e_aparece_nas_falhas():
    bronze, publico = MemoryStore(), MemoryStore()
    publico.put(objeto_nome("#A"), json.dumps({"name": "Ana"}).encode())
    publico.put(objeto_nome("#B"), json.dumps({"name": "Beto"}).encode())
    publico.falhar_na_leitura.add(objeto_nome("#A"))
    coletas = {"#A": ColetaFeita(Frescor(T)), "#B": ColetaFeita(Frescor(T))}
    original = publico.read_if_exists
    publico.read_if_exists = lambda n: (_ for _ in ()).throw(OSError("fora do ar")) if n == objeto_nome("#A") else original(n)
    resumo = publicar_coletados(bronze, publico, coletas, IDENT)
    assert "#A" in resumo.falhas and _json(publico, "#B")["collected_at"] == "2026-12-02T20:00:05Z"


# ---- coleta → publicação, com o repo falso ----

class Repo:
    privados = set()

    def private_tags(self):
        return self.privados

    def __init__(self):
        self.iniciadas, self.finalizadas = [], []

    def start_publish(self, run_id, total, full_run=True):
        self.iniciadas.append((run_id, total, full_run))

    def finish_publish(self, run_id, status, ok, falhas, novas, bytes_, msg, metadata_files=0):
        self.finalizadas.append((run_id, status, ok, falhas, novas, metadata_files))


def _cfg():
    return Config(api_token="t", neon_dsn="d", gcs_bucket="b", publish_after_collect=True, public_bucket="p", pseudonym_secret="segredo-de-teste-0123456789")


def test_publicar_apos_coleta_registra_a_rodada_como_nao_completa():
    bronze, publico, repo = MemoryStore(), MemoryStore(), Repo()
    publico.put(objeto_nome("#A"), json.dumps({"name": "Ana"}).encode())
    stats = RunStats()
    stats.coletas = {"#A": ColetaFeita(Frescor(T))}
    falhas, msg = _publicar_apos_coleta(_cfg(), repo, "20261202T200000Z", stats, bronze=bronze, publico=publico)
    assert (falhas, msg) == (0, None)
    assert repo.iniciadas == [("20261202T200000Z-pub", 1, False)]                      # não conta como rodada completa
    assert repo.finalizadas == [("20261202T200000Z-pub", "success", 1, 0, 0, 1)]       # 1 json gravado


def test_publicar_apos_coleta_com_o_bucket_fora_do_ar_nao_levanta_e_pede_alerta():
    class Quebrado(MemoryStore):
        def write(self, *a, **k):
            raise OSError("bucket fora do ar")

    publico, repo = Quebrado(), Repo()
    publico.put(objeto_nome("#A"), json.dumps({"name": "Ana"}).encode())
    stats = RunStats()
    stats.coletas = {"#A": ColetaFeita(Frescor(T))}
    falhas, msg = _publicar_apos_coleta(_cfg(), repo, "r", stats, bronze=MemoryStore(), publico=publico)
    assert falhas == 1 and "#A" in msg and repo.finalizadas[0][1] == "partial"


def test_sem_consultas_nao_ha_o_que_publicar():
    repo = Repo()
    assert _publicar_apos_coleta(_cfg(), repo, "r", RunStats()) == (0, None) and repo.iniciadas == []


def test_ingest_entrega_a_publicacao_quem_foi_consultado_com_o_frescor():
    t = datetime.now(UTC).replace(microsecond=0)  # o battleTime da API vem em segundos

    class Api:
        def battlelog(self, tag):
            corpo = json.dumps([{"battleTime": (t - timedelta(hours=1, minutes=i)).strftime("%Y%m%dT%H%M%S.000Z")} for i in range(5)]).encode()
            return FetchResult(200, None, 5, corpo) if tag == "#A" else FetchResult(500, "server_error", 5, None)

    class R:
        def active_players(self):
            return [("#A", t - timedelta(hours=3)), ("#B", None)]
        update_run_total = mark_fetched = log_fetch = lambda self, *a, **k: None

    class W:
        def write(self, nome, corpo):
            return "gs://x/" + nome

    stats = RunStats()
    _ingest(Config(api_token="t", neon_dsn="d", gcs_bucket="b"), R(), "r", stats, writer=W(), api=Api())
    assert set(stats.coletas) == {"#A"}                                   # a consulta que falhou não entra
    c = stats.coletas["#A"]
    assert c.novas == 5 and c.frescor.last_battle_at == t - timedelta(hours=1) and not c.frescor.gap_suspected
    assert c.frescor.collected_at >= t


def test_config_exige_bucket_e_segredo_para_encadear(monkeypatch):
    for k, v in {"CLASH_ROYALE_API_TOKEN": "t", "NEON_DSN": "d", "GCS_BUCKET": "b"}.items():
        monkeypatch.setenv(k, v)
    assert not Config.from_env().publish_after_collect
    monkeypatch.setenv("PUBLISH_AFTER_COLLECT", "on")
    with pytest.raises(RuntimeError):
        Config.from_env()
    monkeypatch.setenv("PUBLIC_BUCKET", "p")
    monkeypatch.setenv("PSEUDONYM_SECRET", "segredo-de-teste-0123456789")
    assert Config.from_env().publish_after_collect


def test_adversario_semeado_e_coletado_mas_nunca_publicado():
    """Issue #65: quem tem `publicar = false` fica fora da publicação encadeada (nem o JSON sai)."""
    bronze, publico, repo = MemoryStore(), MemoryStore(), Repo()
    repo.privados = {"#B"}
    publico.put(objeto_nome("#A"), json.dumps({"name": "Ana"}).encode())
    stats = RunStats()
    stats.coletas = {"#A": ColetaFeita(Frescor(T)), "#B": ColetaFeita(Frescor(T))}
    falhas, msg = _publicar_apos_coleta(_cfg(), repo, "r", stats, bronze=bronze, publico=publico)
    assert (falhas, msg) == (0, None)
    assert repo.iniciadas[0][1] == 1, "só o jogador público conta na rodada"
    assert objeto_nome("#B") not in publico.objetos and objeto_publico("#B") not in publico.objetos
    repo2 = Repo()
    repo2.privados = {"#B"}
    stats2 = RunStats()
    stats2.coletas = {"#B": ColetaFeita(Frescor(T))}
    assert _publicar_apos_coleta(_cfg(), repo2, "r2", stats2, bronze=bronze, publico=publico) == (0, None) and repo2.iniciadas == []
