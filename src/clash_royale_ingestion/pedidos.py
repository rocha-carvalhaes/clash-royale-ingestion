"""Fila de pedidos de tag: o lado da VM do cadastro (issue #18, plano em data-royale#51).

O endpoint (Cloud Run) só valida o formato e o captcha e grava um arquivo `pedidos/<TAG>.json` num bucket PRIVADO;
nunca fala com o Neon. Este job lê a fila, e para cada pedido:

  tag inválida        status `invalida`
  já está na lista    status `ativo`; se era um adversário semeado só para coleta (`publicar = false`, issue #65), o pedido
                      libera a publicação e todo o histórico já coletado sai para o bucket público
  a API diz 404       status `nao_encontrado`
  a API diz 200       entra na lista (aprovação automática) e o status vira `ativo`; a coleta normal faz a
                      primeira consulta, o bronze e a publicação (jogador novo vence na hora)
  erro passageiro     o pedido fica na fila e é tentado de novo; depois de TENTATIVAS_MAX, `indisponivel`

O status vai para o bucket público em `status/<TAG>.json` (só a tag e o estado; nada de quem pediu) e a página o lê.
Sem teto de jogadores (decisão do usuário): pedidos além de `max_por_rodada` esperam a próxima rodada, os mais
antigos primeiro. Um 403 (IP fora da chave da API) interrompe tudo e mantém a fila.

Uso:  python -m clash_royale_ingestion.pedidos
Variáveis: REQUESTS_BUCKET (privado), PUBLIC_BUCKET, NEON_DSN, CLASH_ROYALE_API_TOKEN; opcionais:
MAX_PEDIDOS_POR_RODADA (20), HEALTHCHECK_REQUESTS_URL.
Saída: 0 sem problema, 1 algum pedido com erro, 2 fatal.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .api import ClashRoyaleClient
from .healthcheck import Healthcheck
from .stores import GcsStore, Store
from .tags import normalize_tag, tag_for_path

log = logging.getLogger("clash_royale_ingestion")

PREFIXO_FILA = "pedidos/"
TENTATIVAS_MAX = 6          # uma por hora: depois de 6 h de erro da API o pedido vira `indisponivel`
MAX_POR_RODADA = 20
CACHE_STATUS = "no-store"   # a página precisa ver a mudança de estado na hora
TAG_VALIDA = re.compile(r"^#[0289PYLQGRJCUV]{3,15}$")  # os caracteres que o jogo usa nas tags


def objeto_fila(tag: str) -> str:
    return f"{PREFIXO_FILA}{tag_for_path(tag)}.json"


def objeto_status(tag: str) -> str:
    return f"status/{tag_for_path(tag)}.json"


@dataclass
class ResultadoPedidos:
    estados: dict[str, str] = field(default_factory=dict)  # tag -> estado gravado nesta rodada
    esperando: int = 0                                      # pedidos que ficaram para a próxima rodada
    erros: int = 0
    liberados: list[str] = field(default_factory=list)      # adversários semeados que pediram a tag e passaram a ser publicados

    def contar(self, estado: str) -> int:
        return sum(1 for e in self.estados.values() if e == estado)


def _gravar_status(publico: Store, tag: str, estado: str, agora: datetime) -> None:
    corpo = json.dumps({"status": estado, "updated_at": agora.strftime("%Y-%m-%dT%H:%M:%SZ")}, ensure_ascii=False)
    publico.write(objeto_status(tag), corpo.encode("utf-8"), content_type="application/json; charset=utf-8",
                  cache_control=CACHE_STATUS, metadata={})


def _ler_pedido(fila: Store, nome: str) -> dict | None:
    try:
        pedido = json.loads(fila.read(nome))
        return pedido if isinstance(pedido, dict) and isinstance(pedido.get("tag"), str) else None
    except (ValueError, OSError):
        return None


def processar(fila: Store, publico: Store, repo, api: ClashRoyaleClient, *, agora: datetime | None = None,
              max_por_rodada: int = MAX_POR_RODADA, liberar=None) -> ResultadoPedidos:
    """`liberar(tag)`: publica o histórico já coletado de quem acabou de pedir a própria tag (sem ele, a rodada diária faz)."""
    agora = agora or datetime.now(timezone.utc)
    r = ResultadoPedidos()
    pedidos = []
    for nome in fila.list(PREFIXO_FILA):
        pedido = _ler_pedido(fila, nome)
        if pedido is None:  # arquivo ilegível não trava a fila: sai dela
            log.warning("pedido ilegível descartado: %s", nome)
            fila.delete(nome)
            continue
        pedidos.append((str(pedido.get("requested_at", "")), nome, pedido))
    pedidos.sort(key=lambda p: (p[0], p[1]))
    r.esperando = max(0, len(pedidos) - max_por_rodada)

    for _, nome, pedido in pedidos[:max_por_rodada]:
        try:
            tag = normalize_tag(pedido["tag"])
        except ValueError:
            fila.delete(nome)
            continue
        if not TAG_VALIDA.match(tag):
            _gravar_status(publico, tag, "invalida", agora)
            fila.delete(nome)
            r.estados[tag] = "invalida"
            continue
        if repo.player_state(tag) is True:
            if repo.is_published(tag) is False:  # adversário semeado que pediu a própria tag (issue #65)
                repo.set_published(tag, True)
                r.liberados.append(tag)
                if liberar is not None:
                    try:
                        liberar(tag)
                    except Exception:  # a rodada diária completa publica de qualquer jeito
                        log.exception("falha ao publicar o histórico liberado de %s", tag)
            _gravar_status(publico, tag, "ativo", agora)
            fila.delete(nome)
            r.estados[tag] = "ativo"
            continue

        res = api.battlelog(tag)
        if res.error_class is None:
            repo.add_player(tag)
            _gravar_status(publico, tag, "ativo", agora)
            fila.delete(nome)
            r.estados[tag] = "ativo"
        elif res.error_class == "not_found":
            _gravar_status(publico, tag, "nao_encontrado", agora)
            fila.delete(nome)
            r.estados[tag] = "nao_encontrado"
        elif res.error_class == "forbidden":
            raise PermissionError("403: IP de saída não está cadastrado na chave da API")
        else:  # erro passageiro: fica na fila, com a conta das tentativas
            tentativas = int(pedido.get("tentativas", 0)) + 1
            r.erros += 1
            if tentativas >= TENTATIVAS_MAX:
                _gravar_status(publico, tag, "indisponivel", agora)
                fila.delete(nome)
                r.estados[tag] = "indisponivel"
            else:
                pedido["tentativas"] = tentativas
                fila.write(nome, json.dumps(pedido).encode("utf-8"), content_type="application/json",
                           cache_control="no-store", metadata={})
    return r


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    saude = Healthcheck.from_env("HEALTHCHECK_REQUESTS_URL")
    saude.start()
    texto: list[str] = []
    codigo = _executar(texto)
    saude.finish(codigo, "\n".join(texto))
    return codigo


def _publicador_do_historico(repo, publico_bucket: str):
    """Função que publica já o histórico de um jogador liberado; None se faltar o bronze ou o segredo (a rodada diária resolve)."""
    bronze, segredo = os.environ.get("GCS_BUCKET"), os.environ.get("PSEUDONYM_SECRET")
    if not bronze or not segredo:
        log.warning("sem GCS_BUCKET ou PSEUDONYM_SECRET: o histórico liberado sai na rodada diária de publicação")
        return None
    from .publish import publicar
    from .pseudonym import Pseudonymizer

    def liberar(tag: str) -> None:
        # Jogador sem CSV publicado: a listagem do bronze vai do início, então sai todo o histórico coletado.
        resumo = publicar(GcsStore(bronze), GcsStore(publico_bucket), [tag], Pseudonymizer(segredo),
                          frescores=repo.player_freshness())
        if resumo.falhas:
            raise RuntimeError("; ".join(resumo.falhas.values()))

    return liberar


def _executar(texto: list[str]) -> int:
    repo = None
    try:
        fila_bucket, publico_bucket = os.environ["REQUESTS_BUCKET"], os.environ["PUBLIC_BUCKET"]
        dsn, token = os.environ["NEON_DSN"], os.environ["CLASH_ROYALE_API_TOKEN"]
    except KeyError as exc:
        log.error("variável de ambiente ausente: %s", exc.args[0])
        texto.append(f"variável de ambiente ausente: {exc.args[0]}")
        return 2
    try:
        from .repo import Repo

        repo = Repo(dsn)
        api = ClashRoyaleClient(token, os.environ.get("CLASH_ROYALE_API_BASE", "https://api.clashroyale.com/v1"),
                                float(os.environ.get("CLASH_ROYALE_REQUEST_INTERVAL_S", "0.2")), 4, 20.0)
        liberar = _publicador_do_historico(repo, publico_bucket)
        r = processar(GcsStore(fila_bucket), GcsStore(publico_bucket), repo, api,
                      max_por_rodada=int(os.environ.get("MAX_PEDIDOS_POR_RODADA", MAX_POR_RODADA)), liberar=liberar)
    except Exception as exc:
        log.exception("falha fatal")
        texto.append(f"falha fatal: {type(exc).__name__}: {exc}")
        return 2
    finally:
        if repo is not None:
            repo.close()
    texto.append(f"ativos={r.contar('ativo')} nao_encontrados={r.contar('nao_encontrado')} invalidos={r.contar('invalida')} "
                 f"indisponiveis={r.contar('indisponivel')} liberados={len(r.liberados)} erros={r.erros} esperando={r.esperando}")
    log.info(texto[-1])
    return 1 if r.erros else 0


if __name__ == "__main__":
    sys.exit(main())
