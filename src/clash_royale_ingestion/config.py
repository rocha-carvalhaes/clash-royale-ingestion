from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    api_token: str
    neon_dsn: str
    gcs_bucket: str
    api_base: str = "https://api.clashroyale.com/v1"
    request_interval_s: float = 0.2
    max_retries: int = 4
    timeout_s: float = 20.0
    healthcheck_ping_url: str | None = None
    # Coleta adaptativa (issue #42): off = como antes; shadow = calcula e grava o agendamento, mas coleta todos;
    # on = coleta só quem venceu (cron a cada 15 min). Arquivo com o próximo vencimento: o cron sai sem acordar o Neon.
    adaptive_mode: str = "off"
    next_due_file: str = ".proximo_vencimento"

    @classmethod
    def from_env(cls) -> "Config":
        def req(name: str) -> str:
            v = os.environ.get(name)
            if not v:
                raise RuntimeError(f"variável de ambiente ausente: {name}")
            return v

        modo = os.environ.get("ADAPTIVE_MODE", cls.adaptive_mode).strip().lower()
        if modo not in ("off", "shadow", "on"):
            raise RuntimeError(f"ADAPTIVE_MODE inválido: {modo!r} (use off, shadow ou on)")

        return cls(
            api_token=req("CLASH_ROYALE_API_TOKEN"),
            neon_dsn=req("NEON_DSN"),
            gcs_bucket=req("GCS_BUCKET"),
            api_base=os.environ.get("CLASH_ROYALE_API_BASE", cls.api_base),
            request_interval_s=float(os.environ.get("CLASH_ROYALE_REQUEST_INTERVAL_S", cls.request_interval_s)),
            max_retries=int(os.environ.get("CLASH_ROYALE_MAX_RETRIES", cls.max_retries)),
            timeout_s=float(os.environ.get("CLASH_ROYALE_TIMEOUT_S", cls.timeout_s)),
            healthcheck_ping_url=os.environ.get("HEALTHCHECK_PING_URL") or None,
            adaptive_mode=modo,
            next_due_file=os.environ.get("NEXT_DUE_FILE", cls.next_due_file),
        )
