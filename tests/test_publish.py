import gzip
import json
from datetime import datetime, timezone

from clash_royale_ingestion.battles import from_csv
from clash_royale_ingestion.publish import (
    BASE_BRONZE, hora_do_objeto, listar_bronze, objeto_publico, publicar,
)
from clash_royale_ingestion.pseudonym import Pseudonymizer
from clash_royale_ingestion.stores import MemoryStore

IDENT = Pseudonymizer("segredo-de-teste-0123456789")


def _batalha(tempo, eu="#P0Y", adv="#L2C"):
    return {"type": "trail", "battleTime": tempo,
            "team": [{"tag": eu, "name": "Nome Real", "crowns": 1, "startingTrophies": 5000, "trophyChange": 30,
                      "cards": [{"id": 1, "name": "c1", "level": 14}]}],
            "opponent": [{"tag": adv, "name": "Adversario Real", "crowns": 0, "startingTrophies": 4900,
                          "trophyChange": -30, "cards": [{"id": 2, "name": "c2", "level": 14}]}]}


def _coleta(loja, dia, hora, tag, batalhas, sufixo="a"):
    nome = f"{BASE_BRONZE}dt={dia}/hr={hora}/tag={tag}/{sufixo}.json.gz"
    loja.put(nome, gzip.compress(json.dumps(batalhas).encode()))
    return nome


def test_nome_do_objeto():
    quando, tag = hora_do_objeto(f"{BASE_BRONZE}dt=2026-11-28/hr=06/tag=P0Y/x.json.gz")
    assert quando == datetime(2026, 11, 28, 6, tzinfo=timezone.utc) and tag == "P0Y"
    assert hora_do_objeto("outra/coisa.txt") is None
    assert objeto_publico("#p0y") == "jogador/P0Y.csv"


def test_publica_e_o_csv_nao_tem_dado_pessoal():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [_batalha("20261128T050000.000Z"), _batalha("20261128T040000.000Z")])
    resumo = publicar(bronze, publico, ["#P0Y"], IDENT)
    assert not resumo.falhas and resumo.jogadores[0].linhas == 2 and resumo.jogadores[0].gravou
    texto = publico.objetos["jogador/P0Y.csv"][0].decode()
    for proibido in ("Adversario", "Nome Real", "L2C", "#"):
        assert proibido not in texto, proibido
    assert from_csv(texto)[0]["opponent_id"] == IDENT.tag("#L2C")
    assert publico.objetos["jogador/P0Y.csv"][1]["processed_until"].startswith("2026-11-28T06:00")


def test_junta_coletas_com_batalhas_repetidas_sem_duplicar():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [_batalha("20261128T050000.000Z"), _batalha("20261128T040000.000Z")])
    _coleta(bronze, "2026-11-29", "06", "P0Y", [_batalha("20261129T050000.000Z"), _batalha("20261128T050000.000Z")])
    resumo = publicar(bronze, publico, ["#P0Y"], IDENT)
    assert resumo.jogadores[0].linhas == 3


def test_mesma_batalha_nos_dois_lados_tem_o_mesmo_id():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [_batalha("20261128T050000.000Z", eu="#P0Y", adv="#L2C")])
    _coleta(bronze, "2026-11-28", "06", "L2C", [_batalha("20261128T050000.000Z", eu="#L2C", adv="#P0Y")])
    publicar(bronze, publico, ["#P0Y", "#L2C"], IDENT)
    a = from_csv(publico.objetos["jogador/P0Y.csv"][0].decode())[0]["battle_id"]
    b = from_csv(publico.objetos["jogador/L2C.csv"][0].decode())[0]["battle_id"]
    assert a == b


def test_idempotente_e_incremental():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [_batalha("20261128T050000.000Z")])
    publicar(bronze, publico, ["#P0Y"], IDENT)
    primeiro = publico.objetos["jogador/P0Y.csv"][0]
    publico.escritas.clear()
    publicar(bronze, publico, ["#P0Y"], IDENT)           # nada novo: não grava de novo
    assert publico.escritas == [] and publico.objetos["jogador/P0Y.csv"][0] == primeiro
    _coleta(bronze, "2026-11-29", "06", "P0Y", [_batalha("20261129T050000.000Z")], sufixo="b")
    resumo = publicar(bronze, publico, ["#P0Y"], IDENT)
    assert resumo.jogadores[0].linhas == 2 and resumo.jogadores[0].novas == 1


def test_incremental_nao_relê_o_que_ja_foi_processado():
    bronze, publico = MemoryStore(), MemoryStore()
    velho = _coleta(bronze, "2026-11-19", "06", "P0Y", [_batalha("20261119T050000.000Z")])
    _coleta(bronze, "2026-11-20", "06", "P0Y", [_batalha("20261120T050000.000Z")], sufixo="b")
    publicar(bronze, publico, ["#P0Y"], IDENT)
    _coleta(bronze, "2026-11-29", "06", "P0Y", [_batalha("20261129T050000.000Z")], sufixo="c")
    bronze.falhar_na_leitura.add(velho)                   # o objeto anterior à marca não pode ser relido
    resumo = publicar(bronze, publico, ["#P0Y"], IDENT)
    assert not resumo.falhas and resumo.jogadores[0].linhas == 3


def test_historico_ja_publicado_sobrevive_se_o_bronze_perder_o_objeto():
    bronze, publico = MemoryStore(), MemoryStore()
    nome = _coleta(bronze, "2026-11-28", "06", "P0Y", [_batalha("20261128T050000.000Z")])
    publicar(bronze, publico, ["#P0Y"], IDENT)
    del bronze.objetos[nome]
    _coleta(bronze, "2026-11-29", "06", "P0Y", [_batalha("20261129T050000.000Z")], sufixo="b")
    assert publicar(bronze, publico, ["#P0Y"], IDENT).jogadores[0].linhas == 2


def test_falha_de_um_jogador_nao_impede_os_outros():
    bronze, publico = MemoryStore(), MemoryStore()
    ruim = _coleta(bronze, "2026-11-28", "06", "P0Y", [_batalha("20261128T050000.000Z")])
    _coleta(bronze, "2026-11-28", "06", "L2C", [_batalha("20261128T050000.000Z", eu="#L2C", adv="#P0Y")])
    bronze.falhar_na_leitura.add(ruim)
    resumo = publicar(bronze, publico, ["#P0Y", "#L2C"], IDENT)
    assert "#P0Y" in resumo.falhas and "jogador/L2C.csv" in publico.objetos and "jogador/P0Y.csv" not in publico.objetos


def test_dry_run_nao_grava_e_jogador_sem_dados_nao_cria_arquivo():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [_batalha("20261128T050000.000Z")])
    resumo = publicar(bronze, publico, ["#P0Y", "#SEM"], IDENT, dry_run=True)
    assert publico.objetos == {} and resumo.jogadores[0].gravou
    publicar(bronze, publico, ["#SEM"], IDENT)
    assert "jogador/SEM.csv" not in publico.objetos


def test_corpo_que_nao_e_lista_nao_quebra():
    bronze, publico = MemoryStore(), MemoryStore()
    nome = f"{BASE_BRONZE}dt=2026-11-28/hr=06/tag=P0Y/erro.json.gz"
    bronze.put(nome, gzip.compress(b'{"reason":"notFound"}'))
    resumo = publicar(bronze, publico, ["#P0Y"], IDENT)
    assert not resumo.falhas and "jogador/P0Y.csv" not in publico.objetos


def test_listar_bronze_so_pega_os_dias_pedidos():
    bronze = MemoryStore()
    hoje = datetime.now(timezone.utc)
    antigo = _coleta(bronze, "2020-01-01", "06", "P0Y", [])
    novo = _coleta(bronze, hoje.strftime("%Y-%m-%d"), "00", "P0Y", [])
    grupos = listar_bronze(bronze, hoje.replace(hour=0, minute=0, second=0, microsecond=0))
    nomes = [n for _, n in grupos["P0Y"]]
    assert novo in nomes and antigo not in nomes


def test_jogador_sem_batalhas_guarda_o_avanco_sem_criar_csv():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [])
    resumo = publicar(bronze, publico, ["#P0Y"], IDENT)
    assert not resumo.falhas and not resumo.jogadores[0].gravou
    assert list(publico.objetos) == ["estado/P0Y"]
    assert publico.objetos["estado/P0Y"][1]["processed_until"].startswith("2026-11-28T06:00")
    publico.escritas.clear()
    publicar(bronze, publico, ["#P0Y"], IDENT)           # nada novo: não regrava o estado
    assert publico.escritas == []


def test_jogador_sem_batalhas_nao_faz_reler_nem_listar_o_bronze_inteiro():
    class Registra(MemoryStore):
        def list(self, prefix):
            self.prefixos.append(prefix)
            return super().list(prefix)

    bronze, publico = Registra(), MemoryStore()
    bronze.prefixos = []
    hoje = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    velho = _coleta(bronze, "2026-11-19", "06", "P0Y", [])
    _coleta(bronze, hoje, "00", "P0Y", [], sufixo="b")
    _coleta(bronze, hoje, "00", "L2C", [_batalha("20261128T050000.000Z", eu="#L2C", adv="#P0Y")])
    publicar(bronze, publico, ["#P0Y", "#L2C"], IDENT)
    bronze.prefixos.clear()
    bronze.falhar_na_leitura.add(velho)
    resumo = publicar(bronze, publico, ["#P0Y", "#L2C"], IDENT)
    assert not resumo.falhas and BASE_BRONZE not in bronze.prefixos


def test_jogador_que_volta_a_jogar_ganha_csv_e_passa_a_usar_a_marca_dele():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [])
    publicar(bronze, publico, ["#P0Y"], IDENT)
    _coleta(bronze, "2026-11-29", "06", "P0Y", [_batalha("20261129T050000.000Z")], sufixo="b")
    resumo = publicar(bronze, publico, ["#P0Y"], IDENT)
    assert resumo.jogadores[0].linhas == 1 and resumo.jogadores[0].gravou
    assert publico.objetos["jogador/P0Y.csv"][1]["processed_until"].startswith("2026-11-29T06:00")
    publico.escritas.clear()
    publicar(bronze, publico, ["#P0Y"], IDENT)           # o estado antigo não faz regravar nada
    assert publico.escritas == []


def test_dry_run_nao_grava_estado():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [])
    publicar(bronze, publico, ["#P0Y"], IDENT, dry_run=True)
    assert publico.objetos == {}


def _com_nome(tempo, nome, eu="#P0Y"):
    b = _batalha(tempo, eu=eu)
    b["team"][0]["name"] = nome
    return b


def _nome_publicado(publico, tag="P0Y"):
    bruto, meta = publico.objetos[f"jogador/{tag}.json"]
    return json.loads(bruto.decode("utf-8")), meta


def test_publica_o_nome_do_jogador_em_arquivo_separado():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [_com_nome("20261128T050000.000Z", "Zé Ðragão")])
    resumo = publicar(bronze, publico, ["#P0Y"], IDENT)
    assert resumo.jogadores[0].json_gravou
    assert _nome_publicado(publico)[0] == {"name": "Zé Ðragão"}
    assert "Zé" in publico.objetos["jogador/P0Y.json"][0].decode("utf-8")      # UTF-8 legível, sem \u
    assert "Zé" not in publico.objetos["jogador/P0Y.csv"][0].decode("utf-8")   # o CSV continua sem nome


def test_nome_nao_e_regravado_sem_mudanca_e_acompanha_a_troca():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [_com_nome("20261128T050000.000Z", "Antigo")])
    publicar(bronze, publico, ["#P0Y"], IDENT)
    publico.escritas.clear()
    publicar(bronze, publico, ["#P0Y"], IDENT)
    assert publico.escritas == []
    _coleta(bronze, "2026-11-29", "06", "P0Y", [_com_nome("20261129T050000.000Z", "Novo")], sufixo="b")
    publicar(bronze, publico, ["#P0Y"], IDENT)
    assert _nome_publicado(publico)[0] == {"name": "Novo"}


def test_nome_vem_da_batalha_mais_recente_e_do_proprio_jogador():
    bronze, publico = MemoryStore(), MemoryStore()
    velha = _com_nome("20261128T040000.000Z", "Velho")
    nova = _com_nome("20261128T050000.000Z", "Recente")
    nova["team"].insert(0, {"tag": "#PARCEIRO", "name": "Parceiro", "crowns": 1, "cards": []})   # 2 contra 2
    _coleta(bronze, "2026-11-28", "06", "P0Y", [nova, velha])
    publicar(bronze, publico, ["#P0Y"], IDENT)
    assert _nome_publicado(publico)[0] == {"name": "Recente"}


def test_sem_batalhas_nao_ha_arquivo_de_nome_e_dry_run_nao_grava():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "SEM", [])
    _coleta(bronze, "2026-11-28", "06", "P0Y", [_com_nome("20261128T050000.000Z", "Nome")])
    publicar(bronze, publico, ["#SEM"], IDENT)
    assert "jogador/SEM.json" not in publico.objetos
    resumo = publicar(bronze, MemoryStore(), ["#P0Y"], IDENT, dry_run=True)
    assert resumo.jogadores[0].json_gravou
    vazio = MemoryStore()
    publicar(bronze, vazio, ["#P0Y"], IDENT, dry_run=True)
    assert vazio.objetos == {}


def test_arquivo_de_nome_corrompido_e_regravado():
    bronze, publico = MemoryStore(), MemoryStore()
    _coleta(bronze, "2026-11-28", "06", "P0Y", [_com_nome("20261128T050000.000Z", "Nome")])
    publico.put("jogador/P0Y.json", b"nao e json")
    publicar(bronze, publico, ["#P0Y"], IDENT)
    assert _nome_publicado(publico)[0] == {"name": "Nome"}


# ---- bronze só com batalha nova (issue #43): a listagem não pode voltar no tempo por causa de um jogador parado ----

class LojaQueConta(MemoryStore):
    """Registra os prefixos listados, para provar quantos dias do bronze o job olhou."""

    def __init__(self):
        super().__init__()
        self.prefixos = []

    def list(self, prefixo):
        self.prefixos.append(prefixo)
        return super().list(prefixo)


def _publicado_com_marca(publico, tag, marca):
    publico.put(objeto_publico(tag), b"battle_id,battle_time\n", {"processed_until": marca})


def test_marca_antiga_de_jogador_parado_nao_arrasta_a_listagem_para_dias_atras():
    bronze, publico = LojaQueConta(), MemoryStore()
    _publicado_com_marca(publico, "#P0Y", "2026-10-01T06:00:00+00:00")        # parado há 2 meses: nenhum objeto novo
    piso = datetime(2026, 11, 28, 6, tzinfo=timezone.utc)
    publicar(bronze, publico, ["#P0Y"], IDENT, desde_minimo=piso)
    dias = {p.split("dt=")[1].rstrip("/") for p in bronze.prefixos if "dt=" in p}
    assert min(dias) == "2026-11-28", dias
    bronze2 = LojaQueConta()
    publicar(bronze2, publico, ["#P0Y"], IDENT)                               # sem piso: volta ao começo da marca
    assert min(p.split("dt=")[1].rstrip("/") for p in bronze2.prefixos if "dt=" in p) == "2026-10-01"


def test_objeto_novo_depois_do_piso_ainda_e_publicado_para_o_jogador_de_marca_antiga():
    bronze, publico = MemoryStore(), MemoryStore()
    _publicado_com_marca(publico, "#P0Y", "2026-10-01T06:00:00+00:00")
    _coleta(bronze, "2026-12-02", "06", "P0Y", [_batalha("20261202T050000.000Z")])
    resumo = publicar(bronze, publico, ["#P0Y"], IDENT, desde_minimo=datetime(2026, 11, 28, 6, tzinfo=timezone.utc))
    assert resumo.jogadores[0].novas == 1 and resumo.jogadores[0].gravou
    assert publico.objetos[objeto_publico("#P0Y")][1]["processed_until"].startswith("2026-12-02T06:00")


def test_jogador_novo_sem_marca_continua_listando_tudo_mesmo_com_piso():
    bronze, publico = LojaQueConta(), MemoryStore()
    _coleta(bronze, "2026-11-20", "06", "P0Y", [_batalha("20261120T050000.000Z")])
    resumo = publicar(bronze, publico, ["#P0Y"], IDENT, desde_minimo=datetime(2026, 11, 28, tzinfo=timezone.utc))
    assert resumo.jogadores[0].linhas == 1, "o piso não pode esconder o histórico de quem ainda não tem arquivo"
