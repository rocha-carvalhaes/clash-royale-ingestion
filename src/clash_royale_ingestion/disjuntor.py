"""Disjuntor da coleta (issue #63): para a rodada cedo quando a API do jogo está fora do ar.

Em 2026-12-15 a API respondeu 503 por uns 4 minutos e a rodada das 08:00 UTC insistiu em cada um dos 52 jogadores
(4 tentativas com recuo de 15 s cada), gastando cerca de 9 minutos e dezenas de chamadas inúteis. Com o disjuntor,
depois de `limite` falhas seguidas da API a rodada encerra; quem não foi consultado continua vencido e entra na rodada
seguinte (15 minutos depois). Só vale no modo adaptativo `on`: nos outros a coleta é diária e quem fica de fora
esperaria 24 h.
"""
from __future__ import annotations

from dataclasses import dataclass

# Falhas que indicam a API (ou a rede da VM) fora do ar. 404, 429 e erro de gravação no GCS não entram: são de
# um jogador, do ritmo de consultas ou do nosso lado.
FALHAS_DA_API = frozenset({"server_error", "timeout", "network_error"})


@dataclass
class Disjuntor:
    limite: int            # 0 desliga
    seguidas: int = 0
    aberto: bool = False

    def registrar(self, error_class: str | None) -> bool:
        """Registra o resultado de uma consulta e diz se o disjuntor abriu (a rodada deve parar)."""
        if error_class in FALHAS_DA_API:
            self.seguidas += 1
            if self.limite > 0 and self.seguidas >= self.limite:
                self.aberto = True
        else:
            self.seguidas = 0
        return self.aberto
