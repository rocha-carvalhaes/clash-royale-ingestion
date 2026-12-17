"""Quando consultar cada jogador (issue #42, plano em data-royale#51).

Função pura: sem rede, sem banco, sem relógio. Recebe o estado do jogador, o horário das batalhas que a API
devolveu e a hora atual, e diz quando consultar de novo.

Regra por faixa de atividade (simulada em tests/test_schedule.py contra fluxos reais e sintéticos):

  ativo      batalha nos últimos 7 dias            1 h
  pesado     ≥ 40 batalhas por dia                 1 h (igual ao ativo: uma partida dura ~3 min, são ≤ 20 por hora e o log guarda 30)
  lacuna     log cheio e todas as batalhas novas   15 min, até 2 consultas seguidas sem lacuna
  dormente   sem batalha há mais de 7 dias         dobra a cada consulta (2, 4, 8, 16 e 24 h); batalha nova volta a 1 h
  falha      erro da API                           recua 15 min, 30 min e 1 h

Os vencimentos de 1 h ou mais caem **na hora cheia** (os de 15 min, no quarto de hora): todos os ativos vencem
juntos, então a VM acorda o Neon uma vez por hora e não a cada 15 min (limite de 100 CU-h por mês do plano).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

LOG_API = 30                          # batalhas que a API devolve por consulta
PESADO_POR_DIA = 40                   # só dá nome à faixa no monitoramento; a cadência é a do ativo (a lacuna cobre o log estourado)
DORMENTE_APOS = timedelta(days=7)
INTERVALO_MIN = timedelta(minutes=15)
INTERVALO_ATIVO = timedelta(hours=1)
INTERVALO_MAX = timedelta(hours=24)
CONSULTAS_SEM_LACUNA = 2              # depois de uma lacuna, quantas consultas seguidas sem lacuna voltam ao normal
FALHAS_MAX_RECUO = 2                  # 15 min, 30 min, 1 h

FAIXAS = ("novo", "ativo", "pesado", "lacuna", "dormente", "falha")


@dataclass(frozen=True)
class Agenda:
    """O que a regra precisa lembrar entre uma consulta e a seguinte (colunas de `players_watchlist`)."""

    intervalo: timedelta | None = None      # último intervalo usado; base da dobra do dormente
    sem_lacuna: int = CONSULTAS_SEM_LACUNA  # consultas seguidas sem lacuna (começa "normal")
    dormente_desde: datetime | None = None
    falhas: int = 0                         # falhas seguidas da API


@dataclass(frozen=True)
class Decisao:
    proximo: datetime                       # quando consultar de novo (já na grade de hora cheia ou de quarto de hora)
    intervalo: timedelta
    faixa: str                              # uma de FAIXAS
    lacuna: bool                            # esta consulta indicou lacuna
    agenda: Agenda


def lacuna_suspeita(total: int, novas: int, primeira: bool, log_max: int = LOG_API) -> bool:
    """O log veio cheio e todas as batalhas são novas: o jogador pode ter passado das 30 desde a última consulta.

    Na primeira consulta de um jogador tudo é novo por definição, então não conta.
    """
    return (not primeira) and total >= log_max and novas >= total


def ritmo_por_dia(tempos: list[datetime], agora: datetime, log_max: int = LOG_API) -> float:
    """Batalhas por dia que o log indica. Com o log cheio, 30 é só um piso: usa a janela de tempo que essas
    batalhas ocupam (30 em 5 h são 144 por dia), não 24 h."""
    if tempos and len(tempos) >= log_max:
        janela_h = max(1.0, (agora - min(tempos)).total_seconds() / 3600)
        return len(tempos) / janela_h * 24
    return float(sum(1 for t in tempos if t > agora - timedelta(hours=24)))


def _piso(momento: datetime, grade: timedelta) -> datetime:
    base = momento.replace(minute=0, second=0, microsecond=0)
    minutos = (momento - base) // grade * grade
    return base + minutos


def vencimento(agora: datetime, intervalo: timedelta) -> datetime:
    """Próximo vencimento na grade: hora cheia (intervalo ≥ 1 h) ou quarto de hora (menor).

    Leva o fim do intervalo **para baixo**, até a grade, então a consulta nunca passa do intervalo: 06:00:20 + 1 h
    vira 07:00 e 08:30 + 1 h vira 09:00 (30 min depois, e não 10:00). Se isso cair a menos de uma pequena margem
    (consulta que rodou segundos antes da hora), soma uma grade: 05:59:58 + 1 h vira 07:00, e não 06:00 de novo.
    """
    grade = INTERVALO_ATIVO if intervalo >= INTERVALO_ATIVO else INTERVALO_MIN
    alvo = _piso(agora + intervalo, grade)
    if alvo - agora < grade / 4:
        alvo += grade
    return alvo


def decidir(
    agenda: Agenda,
    tempos: list[datetime],
    agora: datetime,
    *,
    novas: int,
    primeira: bool,
    falhou: bool = False,
) -> Decisao:
    """Decide o próximo vencimento de um jogador depois de uma consulta.

    `tempos`: horário de todas as batalhas do log; `novas`: quantas são mais novas que a última batalha vista;
    `primeira`: primeira consulta do jogador; `falhou`: a consulta deu erro (e `tempos` não vale).
    """
    if falhou:
        falhas = min(agenda.falhas + 1, FALHAS_MAX_RECUO + 1)
        intervalo = min(INTERVALO_ATIVO, INTERVALO_MIN * 2 ** (falhas - 1))
        return Decisao(vencimento(agora, intervalo), intervalo, "falha", False, replace(agenda, falhas=falhas))

    agenda = replace(agenda, falhas=0)
    lacuna = lacuna_suspeita(len(tempos), novas, primeira)
    sem_lacuna = 0 if lacuna else min(agenda.sem_lacuna + 1, CONSULTAS_SEM_LACUNA)
    agenda = replace(agenda, sem_lacuna=sem_lacuna)

    if lacuna or sem_lacuna < CONSULTAS_SEM_LACUNA:
        return Decisao(vencimento(agora, INTERVALO_MIN), INTERVALO_MIN, "lacuna", lacuna, replace(agenda, intervalo=INTERVALO_MIN))

    ultima = max(tempos) if tempos else None
    if ultima is None or agora - ultima > DORMENTE_APOS:
        base = agenda.intervalo if agenda.dormente_desde and agenda.intervalo else INTERVALO_ATIVO
        intervalo = min(INTERVALO_MAX, base * 2)
        nova = replace(agenda, intervalo=intervalo, dormente_desde=agenda.dormente_desde or agora)
        return Decisao(vencimento(agora, intervalo), intervalo, "dormente", False, nova)

    if ritmo_por_dia(tempos, agora) >= PESADO_POR_DIA:
        faixa, intervalo = "pesado", INTERVALO_ATIVO
    else:
        faixa, intervalo = ("novo" if primeira else "ativo"), INTERVALO_ATIVO
    return Decisao(vencimento(agora, intervalo), intervalo, faixa, False, replace(agenda, intervalo=intervalo, dormente_desde=None))
