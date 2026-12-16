# Como investigar falhas da ingestão

Onde cada coisa fica registrada, as consultas para o Neon e como ler o resultado. Nasceu da investigação de 2026-12-15 (issue #63). O Neon tem o `fetch_log` (uma linha por consulta), o `run_log` (uma por execução) e o `publish_log` (uma por publicação).

## Primeira pergunta: foi geral, de um jogador ou do nosso lado?
```sql
-- 1. falhas por tipo e por dia (últimos 7 dias)
SELECT date_trunc('day', requested_at)::date AS dia, error_class, status_code, count(*) AS n
FROM fetch_log WHERE error_class IS NOT NULL AND requested_at > now() - interval '7 days'
GROUP BY 1, 2, 3 ORDER BY 1 DESC, n DESC;

-- 2. quais jogadores falham mais (e se é sempre o mesmo)
SELECT subject_tag, error_class, count(*) AS falhas, min(requested_at) AS desde, max(requested_at) AS ate
FROM fetch_log WHERE error_class IS NOT NULL AND requested_at > now() - interval '7 days'
GROUP BY 1, 2 ORDER BY falhas DESC LIMIT 15;

-- 3. em que hora as falhas se concentram
SELECT extract(hour FROM requested_at) AS hora_utc, count(*) AS falhas
FROM fetch_log WHERE error_class IS NOT NULL AND requested_at > now() - interval '7 days' GROUP BY 1 ORDER BY 1;

-- 4. execuções que não deram certo (error_message traz o resumo: "36 falhas: 35×503, 1×500; ...")
SELECT started_at, status, tags_total, tags_failed, left(error_message, 160) AS erro
FROM run_log WHERE status <> 'success' AND started_at > now() - interval '7 days' ORDER BY started_at DESC LIMIT 15;

-- 5. publicações que falharam
SELECT started_at, status, players_failed, left(error_message, 120) AS erro
FROM publish_log WHERE status <> 'success' AND started_at > now() - interval '7 days' ORDER BY started_at DESC LIMIT 10;
```

## Como ler
| O que aparece | Significa | Caminho |
|---|---|---|
| Muitas falhas `server_error` (500, 502, 503), todas na mesma rodada e em sequência | A API do jogo caiu ou estava em manutenção. Não é defeito nosso | Conferir a recuperação (abaixo). O disjuntor encerra a rodada cedo |
| `timeout` ou `network_error` em sequência | API lenta ou a rede da VM com problema | Mesmo caminho; se persistir, olhar a VM |
| `forbidden` (403) | O IP de saída da VM não bate com a chave da API | Fatal; ver `docs/mudancas-gcp.md` (IP estático e chave) |
| `rate_limited` (429) | Pedidos demais | Aumentar `CLASH_ROYALE_REQUEST_INTERVAL_S` |
| `not_found` (404) do mesmo jogador, vários dias | Conta apagada ou tag errada | Decidir se desativa o jogador (hoje ele recua para 1 h e continua tentando) |
| `rodada lenta: X min para N jogadores` em `error_message` | A rodada passou de `RUN_SLOW_SECONDS` (12 min): lista grande demais, API lenta ou muita gente vencendo junto | Ver `docs/semear-adversarios.md` (teto de adversários) e a duração das rodadas em `run_log` |
| `storage_error` | Falha ao gravar no GCS, quase sempre permissão | `docs/mudancas-gcp.md`, seção "Se algo falhar" |

## Confirmar que a recuperação aconteceu
```sql
SELECT count(*) FILTER (WHERE poll_failures > 0) AS ainda_com_falha,
       count(*) FILTER (WHERE next_fetch_at < now() - interval '1 hour') AS atrasados
FROM players_watchlist WHERE is_active;

SELECT subject_tag, requested_at FROM fetch_log
WHERE gap_suspected AND requested_at > '2026-12-15 08:00+00' ORDER BY requested_at;  -- troque a data pelo início do incidente
```
Os dois vazios (zero e nenhuma linha) significam que nada se perdeu: a API devolve as últimas ~30 batalhas, e quem não passou delas durante a queda reaparece na rodada seguinte.

## Erro bruto na VM
```bash
gcloud compute ssh clash-royale-ingestion-vm --zone us-central1-a --tunnel-through-iap \
  -- "grep -h 'fetch_failed\|api_outage\|storage_failed' /var/log/clash-royale-ingestion.log | tail -40"
```

## Disjuntor (issue #63)
No modo `ADAPTIVE_MODE=on`, depois de `API_OUTAGE_THRESHOLD` falhas seguidas da API (`server_error`, `timeout` ou `network_error`; padrão 5; 0 desliga) a rodada encerra cedo, com o evento `api_outage` no log e o resumo no `run_log.error_message`. Os jogadores que ficaram de fora continuam vencidos e entram na rodada de 15 minutos seguinte. Nos modos `off` e `shadow` o disjuntor não age, porque a coleta é diária e quem ficasse de fora esperaria 24 h.

## O incidente de 2026-12-15, para referência
Rodada das 08:00 UTC: 52 jogadores, 36 falhas (35×503 e 1×500) em cerca de 4 minutos, um jogador a cada ~15 s (o recuo de 1, 2, 4 e 8 s de `api.py`). Antes do disjuntor, essas 36 falhas custaram cerca de 9 minutos de rodada; com ele, as 5 primeiras (cerca de 75 s) bastariam para encerrar.
