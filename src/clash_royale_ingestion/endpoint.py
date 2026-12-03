"""Endpoint do cadastro de tag, para o Cloud Run (issue #18, plano em data-royale#51).

`POST /pedidos` com `{"tag": "...", "token": "<Turnstile>"}`. Só valida e enfileira: grava `pedidos/<TAG>.json` no
bucket PRIVADO e responde. **Nunca fala com o Neon nem com a API do jogo**: quem lê a fila é a VM (`pedidos.py`).

Respostas: 202 recebido | 400 pedido malformado ou tag inválida | 403 captcha reprovado | 404 outra rota |
405 método | 429 passou do limite por origem. A capacidade cheia (503) é do próprio Cloud Run (máximo de instâncias).

Limite por origem (decisão do usuário, 2026-12-03): 5 pedidos novos por hora. Repetir uma tag que já está na fila
ou já é coletada **não conta** e não cria nada. A origem vira um HMAC do IP com um sal secreto; o IP não é guardado.
O contador é um objeto por pedido em `limites/<origem>/<aaaammddhh>/` (apagar por ciclo de vida do bucket, 1 dia).

Variáveis: REQUESTS_BUCKET, PUBLIC_BUCKET, TURNSTILE_SECRET, ORIGIN_SALT; opcionais ALLOWED_ORIGIN
(https://rocha-carvalhaes.github.io) e LIMITE_POR_HORA (5).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

import httpx

from .pedidos import TAG_VALIDA, objeto_fila, objeto_status
from .stores import Store
from .tags import normalize_tag

LIMITE_POR_HORA = 5
TURNSTILE_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TAMANHO_MAX_CORPO = 4096


@dataclass
class Resposta:
    status: int
    corpo: dict


def origem_do_cliente(xff: str | None, remoto: str | None, sal: str) -> str:
    """Identifica a origem sem guardar o IP. No Cloud Run o IP real é o último de X-Forwarded-For (o resto vem do cliente)."""
    ip = (xff.split(",")[-1].strip() if xff else "") or remoto or "desconhecido"
    return hmac.new(sal.encode(), ip.encode(), hashlib.sha256).hexdigest()[:16]


def verificar_turnstile(token: str, segredo: str, ip: str | None = None, cliente: httpx.Client | None = None) -> bool:
    dados = {"secret": segredo, "response": token}
    if ip:
        dados["remoteip"] = ip
    try:
        r = (cliente or httpx).post(TURNSTILE_URL, data=dados, timeout=10)
        return bool(r.status_code == 200 and r.json().get("success") is True)
    except (httpx.HTTPError, ValueError):
        return False


def _pedidos_na_hora(fila: Store, origem: str, hora: str) -> int:
    return sum(1 for _ in fila.list(f"limites/{origem}/{hora}/"))


def tratar(corpo: bytes, *, origem: str, fila: Store, publico: Store, captcha: Callable[[str], bool],
           limite: int = LIMITE_POR_HORA, agora: datetime | None = None) -> Resposta:
    """Lógica do pedido, sem HTTP: facilita o teste."""
    agora = agora or datetime.now(timezone.utc)
    if len(corpo) > TAMANHO_MAX_CORPO:
        return Resposta(400, {"erro": "pedido grande demais"})
    try:
        pedido = json.loads(corpo)
        tag, token = normalize_tag(pedido["tag"]), pedido["token"]
        if not isinstance(token, str) or not token:
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError):
        return Resposta(400, {"erro": "pedido malformado"})
    if not TAG_VALIDA.match(tag):
        return Resposta(400, {"erro": "tag inválida"})

    # Já pedida ou já coletada: responde igual e não gasta o limite nem o captcha.
    if fila.read_if_exists(objeto_fila(tag)) or publico.read_if_exists(objeto_status(tag)):
        return Resposta(202, {"status": "recebido"})

    if not captcha(token):
        return Resposta(403, {"erro": "captcha reprovado"})
    hora = agora.strftime("%Y%m%d%H")
    if _pedidos_na_hora(fila, origem, hora) >= limite:
        return Resposta(429, {"erro": "muitos pedidos"})

    fila.write(f"limites/{origem}/{hora}/{uuid.uuid4().hex}", b"", content_type="text/plain", cache_control="no-store", metadata={})
    corpo_fila = json.dumps({"tag": tag, "requested_at": agora.strftime("%Y-%m-%dT%H:%M:%SZ")})
    fila.write(objeto_fila(tag), corpo_fila.encode(), content_type="application/json", cache_control="no-store", metadata={})
    return Resposta(202, {"status": "recebido"})


def aplicacao(*, fila: Store, publico: Store, segredo: str, sal: str, origem_permitida: str,
              limite: int = LIMITE_POR_HORA, captcha: Callable[[str, str | None], bool] | None = None):
    """Aplicação WSGI (o Cloud Run roda com gunicorn)."""
    verificar = captcha or (lambda token, ip: verificar_turnstile(token, segredo, ip))

    def app(environ, start_response):
        cabecalhos_cors = [
            ("Access-Control-Allow-Origin", origem_permitida),
            ("Access-Control-Allow-Methods", "POST, OPTIONS"),
            ("Access-Control-Allow-Headers", "Content-Type"),
            ("Access-Control-Max-Age", "3600"),
            ("Vary", "Origin"),
        ]

        def responder(status: int, corpo: dict | None = None):
            dados = json.dumps(corpo or {}).encode()
            texto = {200: "OK", 202: "Accepted", 204: "No Content", 400: "Bad Request", 403: "Forbidden",
                     404: "Not Found", 405: "Method Not Allowed", 429: "Too Many Requests"}[status]
            start_response(f"{status} {texto}", cabecalhos_cors + [("Content-Type", "application/json"), ("Content-Length", str(len(dados)))])
            return [dados]

        if environ.get("PATH_INFO") != "/pedidos":
            return responder(404)
        metodo = environ.get("REQUEST_METHOD")
        if metodo == "OPTIONS":
            return responder(204)
        if metodo != "POST":
            return responder(405)
        xff = environ.get("HTTP_X_FORWARDED_FOR")
        remoto = environ.get("REMOTE_ADDR")
        ip = (xff.split(",")[-1].strip() if xff else "") or remoto
        try:
            tamanho = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            tamanho = 0
        corpo = environ["wsgi.input"].read(min(tamanho, TAMANHO_MAX_CORPO + 1))
        r = tratar(corpo, origem=origem_do_cliente(xff, remoto, sal), fila=fila, publico=publico,
                   captcha=lambda token: verificar(token, ip), limite=limite)
        return responder(r.status, r.corpo)

    return app


def criar_app():
    """Ponto de entrada do gunicorn: `gunicorn clash_royale_ingestion.endpoint:criar_app()`."""
    from .stores import GcsStore

    return aplicacao(
        fila=GcsStore(os.environ["REQUESTS_BUCKET"]), publico=GcsStore(os.environ["PUBLIC_BUCKET"]),
        segredo=os.environ["TURNSTILE_SECRET"], sal=os.environ["ORIGIN_SALT"],
        origem_permitida=os.environ.get("ALLOWED_ORIGIN", "https://rocha-carvalhaes.github.io"),
        limite=int(os.environ.get("LIMITE_POR_HORA", LIMITE_POR_HORA)),
    )
