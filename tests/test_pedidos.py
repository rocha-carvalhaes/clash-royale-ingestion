"""Fila de pedidos de tag (issue #18): validação, ativação, status público e falhas."""
import json
from datetime import datetime, timezone

import pytest

from clash_royale_ingestion import pedidos as ped
from clash_royale_ingestion.api import FetchResult
from clash_royale_ingestion.stores import MemoryStore

AGORA = datetime(2026, 12, 3, 18, 0, tzinfo=timezone.utc)


class RepoFalso:
    def __init__(self, existentes=None, privados=()):
        self.estado = dict(existentes or {})  # tag -> ativo
        self.privados = set(privados)         # adversários semeados: coletados e não publicados
        self.adicionados, self.liberados = [], []

    def is_published(self, tag):
        return None if tag not in self.estado else tag not in self.privados

    def set_published(self, tag, publicar):
        (self.privados.discard if publicar else self.privados.add)(tag)
        self.liberados.append(tag)

    def player_state(self, tag):
        return self.estado.get(tag)

    def add_player(self, tag):
        self.estado[tag] = True
        self.adicionados.append(tag)


class ApiFalsa:
    def __init__(self, respostas=None, padrao=200):
        self.respostas, self.padrao, self.chamadas = respostas or {}, padrao, []

    def battlelog(self, tag):
        self.chamadas.append(tag)
        codigo = self.respostas.get(tag, self.padrao)
        erro = {200: None, 404: "not_found", 403: "forbidden", 429: "rate_limited", 500: "server_error"}[codigo]
        return FetchResult(codigo, erro, 5, b"[]" if codigo == 200 else None)


def pedir(fila, tag, quando="2026-12-03T17:00:00Z", **extra):
    fila.put(ped.objeto_fila(tag), json.dumps({"tag": tag, "requested_at": quando, **extra}).encode())


def status(publico, tag):
    return json.loads(publico.objetos[ped.objeto_status(tag)][0])["status"]


def rodar(fila, publico, repo=None, api=None, **kw):
    return ped.processar(fila, publico, repo or RepoFalso(), api or ApiFalsa(), agora=AGORA, **kw)


def test_jogador_que_existe_entra_na_lista_e_ganha_status_ativo():
    fila, publico, repo = MemoryStore(), MemoryStore(), RepoFalso()
    pedir(fila, "#P0Y")
    r = rodar(fila, publico, repo)
    assert repo.adicionados == ["#P0Y"] and status(publico, "#P0Y") == "ativo" and r.estados == {"#P0Y": "ativo"}
    assert ped.objeto_fila("#P0Y") not in fila.objetos, "pedido atendido sai da fila"


def test_o_status_publico_so_tem_a_tag_no_nome_e_o_estado():
    fila, publico = MemoryStore(), MemoryStore()
    pedir(fila, "#P0Y", ip="1.2.3.4")
    rodar(fila, publico)
    corpo = json.loads(publico.objetos["status/P0Y.json"][0])
    assert set(corpo) == {"status", "updated_at"} and "1.2.3.4" not in json.dumps(corpo)
    assert publico.objetos["status/P0Y.json"][1] == {} and ped.CACHE_STATUS == "no-store"


def test_tag_inexistente_na_api_vira_nao_encontrado_e_nao_entra_na_lista():
    fila, publico, repo = MemoryStore(), MemoryStore(), RepoFalso()
    pedir(fila, "#P0Y")
    rodar(fila, publico, repo, ApiFalsa({"#P0Y": 404}))
    assert status(publico, "#P0Y") == "nao_encontrado" and repo.adicionados == [] and not fila.objetos


@pytest.mark.parametrize("tag", ["#ABC", "#P0", "#P0Y8L2C9XXXXXXXXXXXXX", "#P0Y!"])
def test_tag_com_formato_invalido_nem_chega_na_api(tag):
    fila, publico, api = MemoryStore(), MemoryStore(), ApiFalsa()
    pedir(fila, tag)
    rodar(fila, publico, api=api)
    assert status(publico, ped.normalize_tag(tag)) == "invalida" and api.chamadas == []


def test_tag_sem_cerquilha_e_minuscula_e_normalizada():
    fila, publico, repo = MemoryStore(), MemoryStore(), RepoFalso()
    pedir(fila, "p0y")
    rodar(fila, publico, repo)
    assert repo.adicionados == ["#P0Y"]


def test_quem_ja_esta_ativo_nao_gasta_chamada_da_api():
    fila, publico, api = MemoryStore(), MemoryStore(), ApiFalsa()
    pedir(fila, "#P0Y")
    rodar(fila, publico, RepoFalso({"#P0Y": True}), api)
    assert api.chamadas == [] and status(publico, "#P0Y") == "ativo"


def test_jogador_inativo_que_volta_a_pedir_e_reativado():
    fila, publico, repo = MemoryStore(), MemoryStore(), RepoFalso({"#P0Y": False})
    pedir(fila, "#P0Y")
    rodar(fila, publico, repo)
    assert repo.estado["#P0Y"] is True


def test_erro_passageiro_mantem_o_pedido_e_conta_a_tentativa():
    fila, publico, repo = MemoryStore(), MemoryStore(), RepoFalso()
    pedir(fila, "#P0Y")
    r = rodar(fila, publico, repo, ApiFalsa({"#P0Y": 429}))
    assert r.erros == 1 and ped.objeto_fila("#P0Y") in fila.objetos and "status/P0Y.json" not in publico.objetos
    assert json.loads(fila.objetos[ped.objeto_fila("#P0Y")][0])["tentativas"] == 1
    rodar(fila, publico, repo, ApiFalsa())  # a API volta
    assert status(publico, "#P0Y") == "ativo" and not fila.objetos


def test_depois_de_6_tentativas_o_pedido_vira_indisponivel():
    fila, publico = MemoryStore(), MemoryStore()
    pedir(fila, "#P0Y", tentativas=ped.TENTATIVAS_MAX - 1)
    rodar(fila, publico, api=ApiFalsa(padrao=500))
    assert status(publico, "#P0Y") == "indisponivel" and not fila.objetos


def test_403_interrompe_tudo_e_preserva_a_fila():
    fila, publico = MemoryStore(), MemoryStore()
    pedir(fila, "#P0Y")
    with pytest.raises(PermissionError):
        rodar(fila, publico, api=ApiFalsa(padrao=403))
    assert ped.objeto_fila("#P0Y") in fila.objetos


def test_sem_teto_de_jogadores_so_de_vazao_os_mais_antigos_primeiro():
    fila, publico, repo = MemoryStore(), MemoryStore(), RepoFalso()
    tags = ["#P0Y", "#L2C", "#Q9R", "#G8J"]
    for i, t in enumerate(tags):
        pedir(fila, t, quando=f"2026-12-03T1{i}:00:00Z")
    r = rodar(fila, publico, repo, max_por_rodada=3)
    assert repo.adicionados == ["#P0Y", "#L2C", "#Q9R"] and r.esperando == 1
    assert list(fila.objetos) == [ped.objeto_fila("#G8J")], "o que sobrou espera a próxima rodada"
    rodar(fila, publico, repo, max_por_rodada=3)
    assert not fila.objetos and "#G8J" in repo.adicionados


def test_pedido_ilegivel_sai_da_fila_sem_travar_os_outros():
    fila, publico, repo = MemoryStore(), MemoryStore(), RepoFalso()
    fila.put("pedidos/LIXO.json", b"{nao e json")
    pedir(fila, "#P0Y")
    rodar(fila, publico, repo)
    assert repo.adicionados == ["#P0Y"] and not fila.objetos


# ---- main ----

class Registro:
    chamadas = []

    @classmethod
    def from_env(cls, v):
        return cls()

    def start(self):
        Registro.chamadas.append(("start",))

    def finish(self, codigo, resumo):
        Registro.chamadas.append(("fim", codigo, resumo))


def test_main_sem_variaveis_e_codigo_2_e_avisa_o_healthchecks(monkeypatch):
    Registro.chamadas = []
    monkeypatch.setattr(ped, "Healthcheck", Registro)
    for k in ("REQUESTS_BUCKET", "PUBLIC_BUCKET", "NEON_DSN", "CLASH_ROYALE_API_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    assert ped.main([]) == 2 and "REQUESTS_BUCKET" in Registro.chamadas[-1][2]


def test_adversario_semeado_que_pede_a_propria_tag_passa_a_ser_publicado():
    """Issue #65: coletado em privado; ao pedir a tag, o histórico já coletado é liberado."""
    fila, publico = MemoryStore(), MemoryStore()
    pedir(fila, "#P0Y")
    repo, api, liberados = RepoFalso(existentes={"#P0Y": True}, privados={"#P0Y"}), ApiFalsa(), []
    r = ped.processar(fila, publico, repo, api, agora=AGORA, liberar=liberados.append)
    assert r.estados == {"#P0Y": "ativo"} and r.liberados == ["#P0Y"]
    assert repo.is_published("#P0Y") is True and liberados == ["#P0Y"]
    assert api.chamadas == [], "já estava na lista: não gasta chamada da API"


def test_jogador_ja_publico_nao_e_liberado_de_novo():
    fila, publico = MemoryStore(), MemoryStore()
    pedir(fila, "#P0Y")
    repo, liberados = RepoFalso(existentes={"#P0Y": True}), []
    r = ped.processar(fila, publico, repo, ApiFalsa(), agora=AGORA, liberar=liberados.append)
    assert r.liberados == [] and liberados == [] and repo.liberados == []


def test_falha_ao_publicar_o_historico_liberado_nao_derruba_o_pedido():
    fila, publico = MemoryStore(), MemoryStore()
    pedir(fila, "#P0Y")
    repo = RepoFalso(existentes={"#P0Y": True}, privados={"#P0Y"})

    def quebrado(tag):
        raise OSError("bucket fora do ar")

    r = ped.processar(fila, publico, repo, ApiFalsa(), agora=AGORA, liberar=quebrado)
    assert r.estados == {"#P0Y": "ativo"} and repo.is_published("#P0Y") is True
    assert list(fila.list(ped.PREFIXO_FILA)) == [], "o pedido sai da fila; a rodada diária completa publica"
