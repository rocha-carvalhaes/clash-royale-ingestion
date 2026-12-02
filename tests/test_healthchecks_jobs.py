"""Healthchecks da publicação (issue #47): avisa início e fim, com o código de saída, e nunca em simulação."""
import httpx
import pytest

from clash_royale_ingestion import publish as pub
from clash_royale_ingestion.healthcheck import Healthcheck
from clash_royale_ingestion.stores import MemoryStore


class Registro:
    """Substitui o Healthcheck: guarda os pings em vez de chamar a rede."""

    chamadas = []

    def __init__(self, url=None):
        self.url = url

    @classmethod
    def from_env(cls, variavel):
        import os
        return cls(os.environ.get(variavel) or None)

    def start(self):
        Registro.chamadas.append(("start", self.url, None))

    def finish(self, codigo, resumo):
        Registro.chamadas.append(("fim", self.url, codigo, resumo))


@pytest.fixture(autouse=True)
def ambiente(monkeypatch):
    Registro.chamadas = []
    monkeypatch.setattr(pub, "Healthcheck", Registro)
    for k in ("GCS_BUCKET", "PUBLIC_BUCKET", "PSEUDONYM_SECRET", "NEON_DSN", "HEALTHCHECK_PUBLISH_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(pub, "GcsStore", lambda bucket: MemoryStore())


def configurar(monkeypatch):
    monkeypatch.setenv("GCS_BUCKET", "b")
    monkeypatch.setenv("PUBLIC_BUCKET", "p")
    monkeypatch.setenv("PSEUDONYM_SECRET", "segredo-de-teste-0123456789")
    monkeypatch.setenv("HEALTHCHECK_PUBLISH_URL", "https://hc.example/abc")


def test_rodada_com_sucesso_avisa_o_inicio_e_o_fim_com_codigo_zero(monkeypatch):
    configurar(monkeypatch)
    assert pub.main(["--tags", "#P0Y"]) == 0
    assert [c[0] for c in Registro.chamadas] == ["start", "fim"]
    assert Registro.chamadas[1][2] == 0 and "jogadores=1" in Registro.chamadas[1][3]
    assert Registro.chamadas[0][1] == "https://hc.example/abc"


def test_variavel_ausente_vira_codigo_2_e_o_alerta_diz_qual(monkeypatch):
    monkeypatch.setenv("HEALTHCHECK_PUBLISH_URL", "https://hc.example/abc")
    assert pub.main(["--tags", "#P0Y"]) == 2
    fim = Registro.chamadas[-1]
    assert fim[0] == "fim" and fim[2] == 2 and "GCS_BUCKET" in fim[3]


def test_falha_de_jogador_vira_codigo_1(monkeypatch):
    configurar(monkeypatch)

    def quebrado(*a, **k):
        raise OSError("bucket fora do ar")

    monkeypatch.setattr(pub, "publicar_jogador", quebrado)
    assert pub.main(["--tags", "#P0Y"]) == 1
    fim = Registro.chamadas[-1]
    assert fim[2] == 1 and "#P0Y" in fim[3]


def test_simulacao_nao_manda_ping(monkeypatch):
    configurar(monkeypatch)
    assert pub.main(["--tags", "#P0Y", "--dry-run"]) == 0
    assert Registro.chamadas == []


def test_sem_a_variavel_o_healthcheck_nao_faz_nada(monkeypatch):
    monkeypatch.delenv("HEALTHCHECK_PUBLISH_URL", raising=False)
    chamadas = []
    cliente = httpx.Client(transport=httpx.MockTransport(lambda r: chamadas.append(r) or httpx.Response(200)))
    h = Healthcheck.from_env("HEALTHCHECK_PUBLISH_URL", cliente)
    h.start()
    h.finish(0, "x")
    assert chamadas == []
    monkeypatch.setenv("HEALTHCHECK_PUBLISH_URL", "https://hc.example/abc/")
    Healthcheck.from_env("HEALTHCHECK_PUBLISH_URL", cliente).finish(1, "falhou")
    assert len(chamadas) == 1 and str(chamadas[0].url).startswith("https://hc.example/abc/1")
