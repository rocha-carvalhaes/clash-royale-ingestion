"""Semear a watchlist com os adversários já enfrentados (issue #65): extração, filtros, privacidade e a CLI."""
import gzip
import json
import logging
from datetime import datetime, timezone

from clash_royale_ingestion import semear_adversarios as sem
from clash_royale_ingestion.publish import BASE_BRONZE
from clash_royale_ingestion.stores import MemoryStore

ORIGEM = "#2Q0YUJ09R"


def batalha(quando, adversarios, time=(ORIGEM,)):
    return {"battleTime": quando,
            "team": [{"tag": t, "name": "Eu"} for t in time],
            "opponent": [{"tag": t, "name": f"Nome de {t}"} for t in adversarios]}


def coleta(loja, dia, hora, batalhas, tag="2Q0YUJ09R", sufixo="a"):
    nome = f"{BASE_BRONZE}dt={dia}/hr={hora}/tag={tag}/{sufixo}.json.gz"
    loja.put(nome, gzip.compress(json.dumps(batalhas).encode()))


def bronze_de_exemplo():
    b = MemoryStore()
    coleta(b, "2026-12-10", "10", [
        batalha("20261210T090000.000Z", ["#P0Y"]),
        batalha("20261210T080000.000Z", ["#L2C"]),
        batalha("20261210T070000.000Z", ["#P0Y"]),            # P0Y enfrentado de novo
    ])
    coleta(b, "2026-12-11", "10", [
        batalha("20261211T090000.000Z", ["#GRC", "#QJU"], time=(ORIGEM, "#PAR")),   # 2 contra 2: o parceiro não conta
        batalha("20261210T090000.000Z", ["#P0Y"]),            # a mesma batalha de 10/12, vista de novo: não conta duas vezes
        batalha("20261211T080000.000Z", ["#ABC"]),            # tag com caractere que o jogo não usa: ignorada
        batalha("20261211T070000.000Z", ["#2Q0YUJ09R"]),      # a própria origem: ignorada
    ], sufixo="b")
    coleta(b, "2026-12-11", "10", [batalha("20261211T050000.000Z", ["#VVV"])], tag="OUTRO")   # outro jogador: não é a origem
    return b


def test_extrai_adversarios_sem_duplicar_e_sem_parceiro():
    confrontos, n = sem.extrair_adversarios(bronze_de_exemplo(), ORIGEM)
    assert set(confrontos) == {"#P0Y", "#L2C", "#GRC", "#QJU"}
    assert len(confrontos["#P0Y"]) == 2, "duas batalhas distintas, mesmo vista em dois objetos"
    assert "#PAR" not in confrontos and "#VVV" not in confrontos and "#ABC" not in confrontos
    assert n == 6, "batalhas distintas lidas: a repetida em dois objetos conta uma vez"


def test_filtro_por_data_usa_o_horario_da_batalha():
    desde = datetime(2026, 12, 11, tzinfo=timezone.utc)
    confrontos, _ = sem.extrair_adversarios(bronze_de_exemplo(), ORIGEM, desde)
    assert set(confrontos) == {"#GRC", "#QJU"}


def test_escolher_tira_quem_ja_esta_na_lista_e_aplica_os_filtros():
    confrontos, _ = sem.extrair_adversarios(bronze_de_exemplo(), ORIGEM)
    tudo = sem.escolher(confrontos, set())
    assert tudo.distintos == 4 and tudo.ja_na_lista == 0 and set(tudo.candidatos) == {"#P0Y", "#L2C", "#GRC", "#QJU"}
    assert tudo.candidatos[0] == "#P0Y", "o mais enfrentado vem primeiro"
    assert dict(tudo.por_confrontos) == {2: 1, 1: 3}
    r = sem.escolher(confrontos, {"#L2C"})
    assert r.ja_na_lista == 1 and "#L2C" not in r.candidatos
    assert sem.escolher(confrontos, set(), min_confrontos=2).candidatos == ["#P0Y"]
    assert sem.escolher(confrontos, set(), limite=2).candidatos[0] == "#P0Y" and len(sem.escolher(confrontos, set(), limite=2).candidatos) == 2


class RepoFalso:
    def __init__(self, na_lista=()):
        self.na_lista, self.semeados, self.fechado = set(na_lista), None, False

    def all_player_tags(self):
        return self.na_lista

    def seed_private_players(self, tags, origem):
        self.semeados = (list(tags), origem)
        return len(tags)

    def close(self):
        self.fechado = True


def rodar(monkeypatch, caplog, argv, repo, dsn="postgres://x"):
    monkeypatch.setenv("GCS_BUCKET", "bronze")
    if dsn:
        monkeypatch.setenv("NEON_DSN", dsn)
    else:
        monkeypatch.delenv("NEON_DSN", raising=False)
    monkeypatch.setattr(sem, "GcsStore", lambda nome: bronze_de_exemplo())
    import clash_royale_ingestion.repo as repo_mod
    monkeypatch.setattr(repo_mod, "Repo", lambda dsn_: repo)
    with caplog.at_level(logging.INFO):
        codigo = sem.main(argv)
    return codigo, "\n".join(r.getMessage() for r in caplog.records)


def test_por_padrao_so_simula_e_nunca_mostra_tags(monkeypatch, caplog):
    repo = RepoFalso(na_lista={"#L2C"})
    codigo, saida = rodar(monkeypatch, caplog, ["--origem", "2Q0YUJ09R"], repo)
    assert codigo == 0 and repo.semeados is None and repo.fechado
    assert "entrariam: 3" in saida and "já na lista: 1" in saida
    for tag in ("P0Y", "L2C", "GRC", "QJU", "Nome de"):
        assert tag not in saida, f"a saída vazou {tag}"


def test_gravar_insere_como_privado_com_a_origem(monkeypatch, caplog):
    repo = RepoFalso()
    codigo, saida = rodar(monkeypatch, caplog, ["--origem", "#2q0yuj09r", "--gravar"], repo)
    assert codigo == 0
    tags, origem = repo.semeados
    assert set(tags) == {"#P0Y", "#L2C", "#GRC", "#QJU"} and origem == "adversario:#2Q0YUJ09R"
    assert "inseridos na watchlist (coleta sem publicação): 4" in saida


def test_gravar_exige_o_banco_e_tag_invalida_e_recusada(monkeypatch, caplog):
    codigo, _ = rodar(monkeypatch, caplog, ["--origem", "2Q0YUJ09R", "--gravar"], RepoFalso(), dsn=None)
    assert codigo == 2
    codigo, _ = rodar(monkeypatch, caplog, ["--origem", "ABC123"], RepoFalso())
    assert codigo == 2
