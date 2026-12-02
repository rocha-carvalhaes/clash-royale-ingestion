"""O contrato do CSV (docs/contrato-csv.json) e o que o produtor realmente escreve (issue #46)."""
import json
import pathlib
import re

from clash_royale_ingestion.battles import COLUMNS, from_csv, rows_from_body, to_csv
from clash_royale_ingestion.pseudonym import Pseudonymizer
from test_battles import _batalha

CONTRATO = json.loads((pathlib.Path(__file__).resolve().parent.parent / "docs" / "contrato-csv.json").read_text(encoding="utf-8"))
IDENT = Pseudonymizer("segredo-de-teste-0123456789")
INSTANTE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _vazio_ou(f, v):
    return v == "" or f(v)


VALIDADORES = {
    "texto": lambda v: True,
    "inteiro": lambda v: _vazio_ou(lambda x: str(int(x)) == x, v),
    "decimal": lambda v: _vazio_ou(float, v),
    "booleano": lambda v: v in ("true", "false"),
    "instante": lambda v: bool(INSTANTE.match(v)),
    "lista_inteiros": lambda v: all(_vazio_ou(lambda x: str(int(x)) == x, p) for p in v.split(";")),
    "lista_textos": lambda v: True,
}


def test_as_colunas_do_contrato_sao_as_do_produtor_na_mesma_ordem():
    assert [c["nome"] for c in CONTRATO["colunas"]] == COLUMNS
    assert to_csv([]).splitlines()[0] == ",".join(COLUMNS)


def test_o_contrato_esta_bem_formado():
    nomes = [c["nome"] for c in CONTRATO["colunas"]]
    assert len(nomes) == len(set(nomes)) and isinstance(CONTRATO["versao"], int)
    for c in CONTRATO["colunas"]:
        assert c["tipo"] in CONTRATO["tipos"] and c["tipo"] in VALIDADORES, c["nome"]
        assert c["pagina"] in ("obrigatoria", "opcional", "nao_usa") and c["descricao"].strip(), c["nome"]
    assert {c["nome"] for c in CONTRATO["colunas"] if c["pagina"] == "obrigatoria"} == {"battle_time", "result"}


def test_o_que_o_produtor_escreve_obedece_aos_tipos_do_contrato():
    corpo = json.dumps([_batalha("20261128T120000.000Z"), _batalha("20261128T110000.000Z", coroas=(0, 2), parceiro="#Q9R")]).encode()
    linhas = from_csv(to_csv(rows_from_body(corpo, "#P0Y", IDENT)))
    assert len(linhas) == 2
    for linha in linhas:
        for c in CONTRATO["colunas"]:
            valor = linha[c["nome"]]
            assert VALIDADORES[c["tipo"]](valor), f"{c['nome']} ({c['tipo']}): {valor!r}"
            if "valores" in c and valor:
                assert valor in c["valores"], c["nome"]
