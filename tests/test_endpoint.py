"""Endpoint do cadastro de tag (issue #18): validação, captcha, limite por origem e HTTP."""
import io
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from clash_royale_ingestion import endpoint as ep
from clash_royale_ingestion.pedidos import objeto_fila, objeto_status
from clash_royale_ingestion.stores import MemoryStore

AGORA = datetime(2026, 12, 3, 18, 30, tzinfo=timezone.utc)


def corpo(tag="#P0Y", token="tok"):
    return json.dumps({"tag": tag, "token": token}).encode()


def pedir(c=None, *, fila=None, publico=None, captcha=lambda t: True, origem="o1", agora=AGORA, limite=5):
    fila = MemoryStore() if fila is None else fila
    publico = MemoryStore() if publico is None else publico
    return ep.tratar(c or corpo(), origem=origem, fila=fila, publico=publico, captcha=captcha, limite=limite, agora=agora), fila


def test_pedido_valido_grava_na_fila_so_com_tag_e_hora():
    r, fila = pedir()
    assert (r.status, r.corpo) == (202, {"status": "recebido"})
    assert json.loads(fila.objetos[objeto_fila("#P0Y")][0]) == {"tag": "#P0Y", "requested_at": "2026-12-03T18:30:00Z"}


def test_tag_sem_cerquilha_e_minuscula_e_normalizada():
    _, fila = pedir(corpo("p0y"))
    assert objeto_fila("#P0Y") in fila.objetos


@pytest.mark.parametrize("c", [b"nao e json", b"{}", b'{"tag": "#P0Y"}', b'{"tag": 5, "token": "x"}', b'{"tag": "#P0Y", "token": ""}', b"[]"])
def test_pedido_malformado_e_400(c):
    assert pedir(c)[0].status == 400


def test_tag_com_formato_invalido_e_400_e_nao_gasta_captcha():
    chamadas = []
    r, fila = pedir(corpo("#ABC"), captcha=lambda t: chamadas.append(t) or True)
    assert r.status == 400 and chamadas == [] and not fila.objetos


def test_corpo_grande_demais_e_400():
    assert pedir(b"x" * (ep.TAMANHO_MAX_CORPO + 1))[0].status == 400


def test_captcha_reprovado_e_403_e_nada_e_gravado():
    r, fila = pedir(captcha=lambda t: False)
    assert r.status == 403 and not fila.objetos


def test_o_sexto_pedido_da_mesma_origem_na_mesma_hora_e_429():
    fila = MemoryStore()
    tags = ["#P0Y", "#L2C", "#Q9R", "#G8J", "#R0U", "#C2V"]
    status = [pedir(corpo(t), fila=fila)[0].status for t in tags]
    assert status == [202] * 5 + [429]
    assert objeto_fila("#C2V") not in fila.objetos


def test_outra_origem_ou_outra_hora_tem_limite_proprio():
    fila = MemoryStore()
    for t in ["#P0Y", "#L2C", "#Q9R", "#G8J", "#R0U"]:
        pedir(corpo(t), fila=fila)
    assert pedir(corpo("#C2V"), fila=fila, origem="o2")[0].status == 202
    assert pedir(corpo("#J0C"), fila=fila, agora=AGORA + timedelta(hours=1))[0].status == 202


def test_repetir_tag_ja_na_fila_ou_ja_coletada_nao_conta_e_nao_pede_captcha():
    fila, publico = MemoryStore(), MemoryStore()
    pedir(fila=fila, publico=publico)
    publico.put(objeto_status("#L2C"), b'{"status": "ativo"}')
    chamadas = []
    for _ in range(10):
        for t in ("#P0Y", "#L2C"):
            r, _ = pedir(corpo(t), fila=fila, publico=publico, captcha=lambda x: chamadas.append(x) or True)
            assert r.status == 202
    assert chamadas == [] and sum(1 for n in fila.objetos if n.startswith("limites/")) == 1


def test_pedido_repetido_nao_reescreve_o_arquivo_da_fila():
    fila = MemoryStore()
    pedir(fila=fila)
    fila.put(objeto_fila("#P0Y"), b'{"tag": "#P0Y", "requested_at": "x", "tentativas": 3}')
    pedir(fila=fila)
    assert json.loads(fila.objetos[objeto_fila("#P0Y")][0])["tentativas"] == 3


def test_a_origem_e_um_hmac_e_o_ip_nao_aparece_em_nenhum_objeto():
    origem = ep.origem_do_cliente("9.9.9.9, 203.0.113.7", "10.0.0.1", "sal")
    assert origem == ep.origem_do_cliente("1.1.1.1, 203.0.113.7", None, "sal"), "vale o último endereço do X-Forwarded-For"
    assert origem != ep.origem_do_cliente("203.0.113.7", None, "outro-sal") and len(origem) == 16
    _, fila = pedir(origem=origem)
    assert "203.0.113.7" not in json.dumps({n: v[0].decode() for n, v in fila.objetos.items()}) + "".join(fila.objetos)


# ---- Turnstile ----

def _cliente(resposta):
    return httpx.Client(transport=httpx.MockTransport(resposta))


def test_turnstile_aprova_so_com_success_true():
    visto = {}

    def ok(req):
        visto["corpo"] = req.content.decode()
        return httpx.Response(200, json={"success": True})

    assert ep.verificar_turnstile("tok", "segredo", "1.2.3.4", _cliente(ok)) is True
    assert "response=tok" in visto["corpo"] and "remoteip=1.2.3.4" in visto["corpo"]
    assert ep.verificar_turnstile("tok", "s", None, _cliente(lambda r: httpx.Response(200, json={"success": False}))) is False
    assert ep.verificar_turnstile("tok", "s", None, _cliente(lambda r: httpx.Response(500))) is False
    assert ep.verificar_turnstile("tok", "s", None, _cliente(lambda r: httpx.Response(200, text="nao json"))) is False


def test_turnstile_fora_do_ar_reprova_em_vez_de_aprovar():
    def cai(req):
        raise httpx.ConnectError("sem rede")

    assert ep.verificar_turnstile("tok", "s", None, _cliente(cai)) is False


# ---- HTTP (WSGI) ----

def chamar(app, metodo="POST", caminho="/pedidos", corpo_=b"", xff="203.0.113.7"):
    saida = {}
    env = {"REQUEST_METHOD": metodo, "PATH_INFO": caminho, "CONTENT_LENGTH": str(len(corpo_)),
           "wsgi.input": io.BytesIO(corpo_), "HTTP_X_FORWARDED_FOR": xff}
    dados = b"".join(app(env, lambda status, cab: saida.update(status=int(status.split()[0]), cab=dict(cab))))
    return saida["status"], saida["cab"], json.loads(dados)


@pytest.fixture
def app():
    return ep.aplicacao(fila=MemoryStore(), publico=MemoryStore(), segredo="s", sal="sal",
                        origem_permitida="https://rocha-carvalhaes.github.io", captcha=lambda token, ip: token == "tok")


def test_http_pedido_ok_traz_cors_so_da_origem_do_site(app):
    status, cab, corpo_ = chamar(app, corpo_=corpo())
    assert status == 202 and corpo_ == {"status": "recebido"}
    assert cab["Access-Control-Allow-Origin"] == "https://rocha-carvalhaes.github.io"


def test_http_preflight_rotas_e_metodos(app):
    assert chamar(app, "OPTIONS")[0] == 204
    assert chamar(app, "GET")[0] == 405
    assert chamar(app, caminho="/outra")[0] == 404
    assert chamar(app, corpo_=corpo(token="ruim"))[0] == 403


def test_http_o_limite_chega_como_429_pelo_ip_do_cliente(app):
    tags = ["#P0Y", "#L2C", "#Q9R", "#G8J", "#R0U", "#C2V"]
    assert [chamar(app, corpo_=corpo(t))[0] for t in tags] == [202] * 5 + [429]
    assert chamar(app, corpo_=corpo("#J0C"), xff="198.51.100.9")[0] == 202
