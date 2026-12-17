"""Regra de agendamento da coleta (issue #42): casos de tabela e simulação contra fluxos de batalhas."""
import random
from datetime import datetime, timedelta, timezone

import pytest

from clash_royale_ingestion.schedule import (
    Agenda,
    DORMENTE_APOS,
    INTERVALO_ATIVO,
    INTERVALO_MAX,
    INTERVALO_MIN,
    LOG_API,
    decidir,
    lacuna_suspeita,
    ritmo_por_dia,
    vencimento,
)

UTC = timezone.utc
H = timedelta(hours=1)
T0 = datetime(2026, 12, 2, 6, 0, 20, tzinfo=UTC)


def batalhas(agora, horas_atras):
    return [agora - timedelta(hours=h) for h in horas_atras]


# ---- vencimento: grade de hora cheia e de quarto de hora ----

@pytest.mark.parametrize("agora,intervalo,esperado", [
    (datetime(2026, 12, 2, 6, 0, 20, tzinfo=UTC), H, datetime(2026, 12, 2, 7, 0, tzinfo=UTC)),
    (datetime(2026, 12, 2, 5, 59, 58, tzinfo=UTC), H, datetime(2026, 12, 2, 7, 0, tzinfo=UTC)),   # rodou antes da hora: não repete 06:00
    (datetime(2026, 12, 2, 14, 37, tzinfo=UTC), H, datetime(2026, 12, 2, 15, 0, tzinfo=UTC)),
    (datetime(2026, 12, 2, 8, 30, tzinfo=UTC), H, datetime(2026, 12, 2, 9, 0, tzinfo=UTC)),       # não passa do intervalo (nada de 10:00)
    (datetime(2026, 12, 2, 6, 0, 20, tzinfo=UTC), 2 * H, datetime(2026, 12, 2, 8, 0, tzinfo=UTC)),
    (datetime(2026, 12, 2, 6, 0, 20, tzinfo=UTC), INTERVALO_MAX, datetime(2026, 12, 3, 6, 0, tzinfo=UTC)),
    (datetime(2026, 12, 2, 6, 0, 20, tzinfo=UTC), INTERVALO_MIN, datetime(2026, 12, 2, 6, 15, tzinfo=UTC)),
    (datetime(2026, 12, 2, 6, 14, 55, tzinfo=UTC), INTERVALO_MIN, datetime(2026, 12, 2, 6, 30, tzinfo=UTC)),
    (datetime(2026, 12, 2, 6, 30, tzinfo=UTC), 4 * H, datetime(2026, 12, 2, 10, 0, tzinfo=UTC)),
])
def test_vencimento_cai_na_grade(agora, intervalo, esperado):
    assert vencimento(agora, intervalo) == esperado


# ---- lacuna ----

def test_lacuna_so_com_log_cheio_e_tudo_novo_fora_da_primeira_consulta():
    assert lacuna_suspeita(LOG_API, LOG_API, primeira=False)
    assert not lacuna_suspeita(LOG_API, LOG_API, primeira=True)       # primeira consulta: tudo é novo
    assert not lacuna_suspeita(LOG_API, 12, primeira=False)           # houve sobreposição
    assert not lacuna_suspeita(12, 12, primeira=False)                # log não encheu: jogador tem poucas batalhas


def test_lacuna_volta_a_15_min_e_so_normaliza_depois_de_duas_consultas_sem_lacuna():
    ag = Agenda()
    tempos = batalhas(T0, [0.2 * i for i in range(LOG_API)])
    d = decidir(ag, tempos, T0, novas=LOG_API, primeira=False)
    assert d.lacuna and d.faixa == "lacuna" and d.intervalo == INTERVALO_MIN
    d1 = decidir(d.agenda, tempos, T0 + INTERVALO_MIN, novas=3, primeira=False)
    assert d1.faixa == "lacuna" and not d1.lacuna and d1.intervalo == INTERVALO_MIN   # 1ª sem lacuna: ainda 15 min
    quieto = batalhas(T0, [20, 25, 30])
    d2 = decidir(d1.agenda, quieto, T0 + 2 * INTERVALO_MIN, novas=0, primeira=False)
    assert d2.faixa == "ativo" and d2.intervalo == INTERVALO_ATIVO                    # 2ª: volta ao normal


# ---- faixas ----

def test_jogador_ativo_fica_em_1_hora():
    d = decidir(Agenda(), batalhas(T0, [2, 30, 50, 90]), T0, novas=1, primeira=False)
    assert d.faixa == "ativo" and d.intervalo == INTERVALO_ATIVO and d.proximo == datetime(2026, 12, 2, 7, 0, tzinfo=UTC)


def test_primeira_consulta_de_quem_joga_e_marcada_como_nova():
    d = decidir(Agenda(), batalhas(T0, [2, 30, 50]), T0, novas=3, primeira=True)
    assert d.faixa == "novo" and d.intervalo == INTERVALO_ATIVO and not d.lacuna


def test_jogador_pesado_segue_a_cadencia_de_1_hora():
    tempos = batalhas(T0, [i * 0.25 for i in range(LOG_API)])          # 30 batalhas em 7,5 h = 96 por dia
    d = decidir(Agenda(), tempos, T0, novas=8, primeira=False)
    assert d.faixa == "pesado" and d.intervalo == INTERVALO_ATIVO


def test_log_cheio_usa_a_janela_das_30_e_nao_24_horas():
    tempos = batalhas(T0, [i * 0.2 for i in range(LOG_API)])           # 30 em 5,8 h
    assert ritmo_por_dia(tempos, T0) > 120                              # 24 h daria 30
    assert ritmo_por_dia(batalhas(T0, [1, 2, 3, 40]), T0) == 3         # log curto: conta as das últimas 24 h


def test_log_cheio_e_lento_nao_vira_pesado():
    tempos = batalhas(T0, [i * 1.2 for i in range(LOG_API)])           # 30 em 35 h = 20 por dia
    d = decidir(Agenda(), tempos, T0, novas=2, primeira=False)
    assert d.faixa == "ativo" and d.intervalo == INTERVALO_ATIVO


# ---- dormente ----

def test_dormente_dobra_ate_24_horas():
    parado = [T0 - DORMENTE_APOS - timedelta(days=3)]
    ag, agora, vistos = Agenda(), T0, []
    for _ in range(7):
        d = decidir(ag, parado, agora, novas=0, primeira=False)
        assert d.faixa == "dormente"
        vistos.append(d.intervalo)
        ag, agora = d.agenda, d.proximo
    assert vistos == [2 * H, 4 * H, 8 * H, 16 * H, 24 * H, 24 * H, 24 * H]
    assert ag.dormente_desde == T0


def test_batalha_nova_tira_o_jogador_da_dormencia():
    ag = Agenda(intervalo=16 * H, dormente_desde=T0 - timedelta(days=9))
    d = decidir(ag, batalhas(T0, [0.5, 40]), T0, novas=2, primeira=False)
    assert d.faixa == "ativo" and d.intervalo == INTERVALO_ATIVO and d.agenda.dormente_desde is None


def test_log_vazio_conta_como_dormente():
    assert decidir(Agenda(), [], T0, novas=0, primeira=True).faixa == "dormente"


# ---- falha da API ----

def test_falha_recua_ate_1_hora_e_zera_com_o_sucesso():
    ag, vistos = Agenda(), []
    for _ in range(5):
        d = decidir(ag, [], T0, novas=0, primeira=False, falhou=True)
        vistos.append(d.intervalo)
        ag = d.agenda
    assert vistos == [timedelta(minutes=15), timedelta(minutes=30), H, H, H]
    ok = decidir(ag, batalhas(T0, [1, 3]), T0, novas=1, primeira=False)
    assert ok.agenda.falhas == 0 and ok.faixa == "ativo"


# ---- invariantes ----

def test_intervalo_sempre_entre_15_min_e_24_h_e_o_vencimento_fica_no_futuro():
    rnd = random.Random(3)
    ag = Agenda()
    agora = T0
    for _ in range(400):
        n = rnd.choice([0, 0, 1, 2, 5, 12, 30])
        tempos = sorted(agora - timedelta(hours=rnd.uniform(0, 200)) for _ in range(n))
        d = decidir(ag, tempos, agora, novas=rnd.randint(0, n), primeira=rnd.random() < 0.05, falhou=rnd.random() < 0.05)
        assert INTERVALO_MIN <= d.intervalo <= INTERVALO_MAX
        assert d.proximo > agora and d.proximo - agora <= d.intervalo + INTERVALO_ATIVO
        ag, agora = d.agenda, d.proximo


# ---- simulação: fluxos de batalhas contra a regra, com o cron de 15 min ----

def sintetico(dias, sessoes, por_sessao, semente=7):
    rnd = random.Random(semente)
    ini = datetime(2026, 11, 18, tzinfo=UTC)
    out = []
    for d in range(dias):
        livre = ini                    # uma pessoa só joga uma partida por vez: sessões não se sobrepõem
        for _ in range(sessoes):
            t = max(livre, ini + timedelta(days=d, hours=rnd.uniform(6, 23), minutes=rnd.uniform(0, 59)))
            for _ in range(rnd.randint(*por_sessao)):
                out.append(t)
                t += timedelta(minutes=rnd.uniform(2.5, 4.5))
            livre = t
    return sorted(out)


def simular(tempos):
    """Roda o cron a cada 15 min: consulta quem venceu. Devolve (consultas por dia, batalhas perdidas, % em até 1 h, maior atraso)."""
    ini = tempos[0] - H
    fim = tempos[-1] + timedelta(days=2)
    t, vence, ultima, ag, primeira = ini.replace(minute=0, second=0, microsecond=0), ini, ini, Agenda(), True
    consultas = perdidas = 0
    atrasos = []
    while t <= fim:
        if t >= vence:
            novas = [b for b in tempos if ultima < b <= t]
            log = [b for b in tempos if b <= t][-LOG_API:]
            perdidas += max(0, len(novas) - LOG_API)
            atrasos += [(t - b).total_seconds() / 60 for b in novas[-LOG_API:]]
            d = decidir(ag, log, t, novas=len(novas), primeira=primeira)
            ag, vence, ultima, primeira = d.agenda, d.proximo, t, False
            consultas += 1
        t += INTERVALO_MIN
    dias = (fim - ini).total_seconds() / 86400
    return consultas / dias, perdidas, sum(a <= 60 for a in atrasos) / len(atrasos) * 100, max(atrasos)


@pytest.mark.parametrize("nome,tempos", [
    ("casual, ~5 por dia", sintetico(21, 1, (3, 7), semente=11)),
    ("ativo, ~60 por dia", sintetico(14, 3, (15, 25))),
    ("intenso, ~100 por dia", sintetico(14, 5, (15, 25))),
])
def test_simulacao_nao_perde_batalha_e_coleta_em_ate_1_hora(nome, tempos):
    consultas_dia, perdidas, dentro_1h, maior = simular(tempos)
    assert perdidas == 0, nome
    assert dentro_1h >= 99, nome


def test_jogador_parado_gasta_poucas_consultas_e_a_primeira_batalha_de_volta_sai_em_ate_24_horas():
    antes = sintetico(3, 2, (4, 8), semente=5)
    volta = [antes[-1] + timedelta(days=12, hours=3, minutes=m * 4) for m in range(6)]
    consultas_dia, perdidas, _, maior = simular(antes + volta)
    assert perdidas == 0
    assert maior <= 24 * 60 + 60
    assert consultas_dia < 24, "o intervalo longo de quem parou deve baixar a média"
