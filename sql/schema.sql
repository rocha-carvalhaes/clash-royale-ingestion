CREATE TABLE IF NOT EXISTS players_watchlist (
    player_tag      TEXT PRIMARY KEY,           -- '#ABC123'
    is_active       BOOLEAN NOT NULL DEFAULT true,
    added_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_fetched_at TIMESTAMPTZ,
    last_battle_at  TIMESTAMPTZ                 -- battleTime mais recente visto
);

CREATE TABLE IF NOT EXISTS fetch_log (
    fetch_id      UUID PRIMARY KEY,
    endpoint      TEXT NOT NULL,                -- 'battlelog', 'player', 'cards', ...
    subject_tag   TEXT,                         -- nulo para endpoints globais
    run_id        TEXT NOT NULL,                -- identificador da execução diária
    requested_at  TIMESTAMPTZ NOT NULL,
    status_code   INT,
    error_class   TEXT,                         -- 'timeout', 'network_error', 'rate_limited', 'forbidden', 'not_found', 'server_error', 'storage_error'
    latency_ms    INT,
    bytes         INT,
    gcs_uri       TEXT                          -- nulo se não gravou: erro, ou consulta sem batalha nova (issue #43)
);

CREATE INDEX IF NOT EXISTS fetch_log_run_idx ON fetch_log (run_id);
CREATE INDEX IF NOT EXISTS fetch_log_subject_idx ON fetch_log (subject_tag, requested_at DESC);

-- Uma linha por execução. 'running' sem finished_at por muito tempo = execução travada/morta.
CREATE TABLE IF NOT EXISTS run_log (
    run_id        TEXT PRIMARY KEY,
    started_at    TIMESTAMPTZ NOT NULL,
    finished_at   TIMESTAMPTZ,
    status        TEXT NOT NULL,                -- 'running', 'success', 'partial', 'fatal', 'crashed'
    host          TEXT,
    tags_total    INT,
    tags_ok       INT,
    tags_failed   INT,
    bytes_total   BIGINT,
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS run_log_started_idx ON run_log (started_at DESC);

-- Volumetria (adicionadas depois; ADD COLUMN IF NOT EXISTS mantém o script reexecutável)
ALTER TABLE fetch_log ADD COLUMN IF NOT EXISTS battles_count     INT;  -- batalhas no corpo
ALTER TABLE fetch_log ADD COLUMN IF NOT EXISTS new_battles_count INT;  -- mais recentes que o last_battle_at anterior
ALTER TABLE run_log   ADD COLUMN IF NOT EXISTS battles_total     INT;
ALTER TABLE run_log   ADD COLUMN IF NOT EXISTS new_battles_total INT;

-- Coleta adaptativa (issue #42, plano em data-royale#51). Aditivo e reexecutável; aplicar ANTES de ligar ADAPTIVE_MODE.
ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS next_fetch_at    TIMESTAMPTZ;           -- quando consultar de novo (nulo = jogador novo: vence agora)
ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS poll_interval_s  INT;                   -- último intervalo usado (base da dobra do dormente)
ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS no_gap_streak    INT NOT NULL DEFAULT 2; -- consultas seguidas sem lacuna (< 2 = ainda em 15 min)
ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS dormant_since    TIMESTAMPTZ;           -- desde quando está sem batalha há mais de 7 dias
ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS poll_failures    INT NOT NULL DEFAULT 0; -- falhas seguidas da API
ALTER TABLE fetch_log         ADD COLUMN IF NOT EXISTS gap_suspected    BOOLEAN;               -- log cheio e todas as batalhas novas
CREATE INDEX IF NOT EXISTS players_watchlist_due_idx ON players_watchlist (next_fetch_at) WHERE is_active;

-- Publicação dos CSV por jogador no bucket público (issue #29). Tabela própria: não mistura com a ingestão
-- nas views de monitoramento. Uma linha por execução do job `publish`.
CREATE TABLE IF NOT EXISTS publish_log (
    run_id            TEXT PRIMARY KEY,
    started_at        TIMESTAMPTZ NOT NULL,
    finished_at       TIMESTAMPTZ,
    status            TEXT NOT NULL,                -- 'running', 'success', 'partial', 'fatal'
    players_total     INT,
    players_ok        INT,
    players_failed    INT,
    new_battles_total INT,
    bytes_total       BIGINT,
    error_message     TEXT
);
CREATE INDEX IF NOT EXISTS publish_log_started_idx ON publish_log (started_at DESC);
-- Rodada que cobre todos os jogadores ativos (falso em `publish --tags`): só ela serve de piso da listagem do bronze (issue #43).
ALTER TABLE publish_log ADD COLUMN IF NOT EXISTS full_run BOOLEAN;
-- Quantos jogador/<TAG>.json (nome e de quando são os dados) a rodada gravou (issue #44).
ALTER TABLE publish_log ADD COLUMN IF NOT EXISTS metadata_files INT;

-- Reconciliação diária entre o bronze e o CSV publicado (issue #45): batalhas que o bronze tem e o CSV não (faltando)
-- e o contrário (sobrando, aceito: o histórico publicado nunca se perde).
CREATE TABLE IF NOT EXISTS verify_log (
    run_id               TEXT PRIMARY KEY,
    started_at           TIMESTAMPTZ NOT NULL,
    finished_at          TIMESTAMPTZ,
    status               TEXT NOT NULL,                -- 'running', 'success', 'partial', 'fatal'
    players_total        INT,
    players_with_missing INT,
    battles_missing      INT,
    battles_extra        INT,
    error_message        TEXT
);
CREATE INDEX IF NOT EXISTS verify_log_started_idx ON verify_log (started_at DESC);

-- Adversários semeados na lista (issue #65): coletados, mas **sem página nem CSV público** até o próprio jogador
-- pedir a tag (aí `publicar` vira true e todo o histórico coletado é publicado). `origem` diz de onde veio.
ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS publicar BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS origem   TEXT;

-- Semeadura contínua de adversários (issue #65): `semear_adversarios` marca a tag de origem (cujos adversários entram
-- sozinhos, como privados); `ultimo_confronto` é a última vez que a origem o enfrentou (ordena quem sai quando a lista
-- passa do teto); `motivo_saida` diz por que um jogador inativo saiu: 'teto' pode voltar se for enfrentado de novo,
-- 'remocao' (pedido de remoção) nunca volta. Desativação manual por pedido de remoção:
--   UPDATE players_watchlist SET is_active = false, motivo_saida = 'remocao' WHERE player_tag = '#TAG';
ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS semear_adversarios BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS ultimo_confronto    TIMESTAMPTZ;
ALTER TABLE players_watchlist ADD COLUMN IF NOT EXISTS motivo_saida        TEXT;
