"""Reconciliação bronze → CSV (issue #45)."""
import gzip
import json
from datetime import datetime, timedelta, timezone

import pytest

from clash_royale_ingestion import verify as ver
from clash_royale_ingestion.battles import from_csv, rows_from_body, to_csv
from clash_royale_ingestion.publish import BASE_BRONZE, objeto_publico, publicar
from clash_royale_ingestion.pseudonym import Pseudonymizer
from clash_royale_ingestion.stores import MemoryStore
from test_battles import _batalha

IDENT = Pseudonymizer("segredo-de-teste-0123456789")


def coleta(loja, dia, hora, tag, tempos):
    nome = f"{BASE_BRONZE}dt={dia}/hr={hora}/tag={tag}/a.json.gz"
    loja.put(nome, gzip.compress(json.dumps([_batalha(t, eu=f"#{tag}") for t in tempos]).encode()))


def cenario():
    bronze, publico = MemoryStore(), MemoryStore()
    coleta(bronze, "2026-12-01", "06", "P0Y", ["20261201T050000.000Z", "20261201T040000.000Z"])
    coleta(bronze, "2026-12-02", "06", "P0Y", ["20261202T050000.000Z"])
    publicar(bronze, publico, ["#P0Y"], IDENT)
    return bronze, publico


def tirar_do_csv(publico, tag, quantas=1):
    nome = objeto_publico(tag)
    dados, meta = publico.objetos[nome]
    linhas = from_csv(dados.decode())
    publico.put(nome, to_csv(linhas[quantas:]).encode(), meta)  # tira as mais antigas


def conferir(bronze, publico, **kw):
    return ver.verificar(bronze, publico, ["#P0Y"], IDENT, **kw)


def test_publicado_certinho_nao_tem_o_que_corrigir():
    bronze, publico = cenario()
    r = conferir(bronze, publico).jogadores[0]
    assert (r.esperadas, r.publicadas, r.faltando, r.sobrando) == (3, 3, 0, 0)


def test_acha_a_batalha_que_esta_no_bronze_e_nao_no_csv():
    bronze, publico = cenario()
    tirar_do_csv(publico, "#P0Y", 2)
    resumo = conferir(bronze, publico)
    assert resumo.faltando == 2 and [j.tag for j in resumo.com_faltando] == ["#P0Y"]


def test_batalha_a_mais_no_csv_e_so_contada_porque_o_historico_nunca_se_perde():
    bronze, publico = cenario()
    nome = objeto_publico("#P0Y")
    dados, meta = publico.objetos[nome]
    linhas = from_csv(dados.decode())
    extra = dict(linhas[0], battle_id="ffffffffffffffff", battle_time="2026-10-01T00:00:00Z")
    publico.put(nome, to_csv([extra] + linhas).encode(), meta)
    resumo = conferir(bronze, publico)
    assert resumo.sobrando == 1 and resumo.faltando == 0


def test_corrigir_republica_do_inicio_e_depois_nao_falta_nada():
    bronze, publico = cenario()
    tirar_do_csv(publico, "#P0Y", 2)
    r = conferir(bronze, publico, corrigir=True).jogadores[0]
    assert r.corrigido and r.faltando == 0 and r.publicadas == 3
    assert len(from_csv(publico.objetos[objeto_publico("#P0Y")][0].decode())) == 3
    assert conferir(bronze, publico).faltando == 0


def test_corrigir_so_age_em_quem_tem_batalha_faltando():
    bronze, publico = cenario()
    escritas = len(publico.escritas)
    r = conferir(bronze, publico, corrigir=True).jogadores[0]
    assert not r.corrigido and len(publico.escritas) == escritas


def test_jogador_com_bronze_e_sem_csv_falta_tudo_e_o_reparo_cria_o_arquivo():
    bronze, publico = MemoryStore(), MemoryStore()
    coleta(bronze, "2026-12-01", "06", "P0Y", ["20261201T050000.000Z"])
    assert conferir(bronze, publico).faltando == 1
    assert conferir(bronze, publico, corrigir=True).faltando == 0 and objeto_publico("#P0Y") in publico.objetos


def test_jogador_sem_nada_no_bronze_nem_no_csv_esta_em_dia():
    r = conferir(MemoryStore(), MemoryStore()).jogadores[0]
    assert (r.esperadas, r.publicadas, r.faltando) == (0, 0, 0)


def test_janela_de_dias_so_olha_objetos_recentes_e_nao_conta_sobra():
    bronze, publico = MemoryStore(), MemoryStore()
    hoje = datetime.now(timezone.utc)
    velho, novo = hoje - timedelta(days=40), hoje - timedelta(hours=2)
    coleta(bronze, velho.strftime("%Y-%m-%d"), "06", "P0Y", [velho.strftime("%Y%m%dT%H%M%S.000Z")])
    coleta(bronze, novo.strftime("%Y-%m-%d"), novo.strftime("%H"), "P0Y", [novo.strftime("%Y%m%dT%H%M%S.000Z")])
    publicar(bronze, publico, ["#P0Y"], IDENT)
    r = conferir(bronze, publico, dias=7).jogadores[0]
    assert r.esperadas == 1 and r.faltando == 0 and r.sobrando == 0, "o objeto de 40 dias fica fora; a sobra não conta na janela"


def test_falha_de_um_jogador_nao_impede_os_outros():
    bronze, publico = cenario()
    coleta(bronze, "2026-12-02", "06", "L2C", ["20261202T050000.000Z"])
    bronze.falhar_na_leitura.add(f"{BASE_BRONZE}dt=2026-12-02/hr=06/tag=L2C/a.json.gz")
    resumo = ver.verificar(bronze, publico, ["#L2C", "#P0Y"], IDENT)
    assert "#L2C" in resumo.falhas and resumo.jogadores[0].tag == "#P0Y"


# ---- main: Healthchecks e código de saída ----

class Registro:
    chamadas = []

    def __init__(self, url=None):
        self.url = url

    @classmethod
    def from_env(cls, variavel):
        return cls("https://hc.example/verify")

    def start(self):
        Registro.chamadas.append(("start",))

    def finish(self, codigo, resumo):
        Registro.chamadas.append(("fim", codigo, resumo))


@pytest.fixture
def ambiente(monkeypatch):
    Registro.chamadas = []
    monkeypatch.setattr(ver, "Healthcheck", Registro)
    for k in ("GCS_BUCKET", "PUBLIC_BUCKET", "PSEUDONYM_SECRET", "NEON_DSN"):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def preparar(monkeypatch, tirar=0):
    bronze, publico = cenario()
    if tirar:
        tirar_do_csv(publico, "#P0Y", tirar)
    monkeypatch.setenv("GCS_BUCKET", "b")
    monkeypatch.setenv("PUBLIC_BUCKET", "p")
    monkeypatch.setenv("PSEUDONYM_SECRET", "segredo-de-teste-0123456789")
    monkeypatch.setattr(ver, "GcsStore", lambda bucket: bronze if bucket == "b" else publico)
    return bronze, publico


def test_main_tudo_certo_e_codigo_zero(ambiente):
    preparar(ambiente)
    assert ver.main(["--tags", "#P0Y"]) == 0
    assert Registro.chamadas[0] == ("start",) and Registro.chamadas[1][1] == 0 and "faltando=0" in Registro.chamadas[1][2]


def test_main_com_batalha_faltando_vira_codigo_1_e_o_alerta_diz_quantas(ambiente):
    preparar(ambiente, tirar=2)
    assert ver.main(["--tags", "#P0Y"]) == 1
    assert Registro.chamadas[1][1] == 1 and "faltando=2" in Registro.chamadas[1][2]


def test_main_com_corrigir_repara_e_termina_em_zero(ambiente):
    preparar(ambiente, tirar=2)
    assert ver.main(["--tags", "#P0Y", "--corrigir"]) == 0
    assert "corrigidos=1" in Registro.chamadas[1][2]


def test_main_variavel_ausente_e_codigo_2(ambiente):
    assert ver.main(["--tags", "#P0Y"]) == 2 and "GCS_BUCKET" in Registro.chamadas[-1][2]
