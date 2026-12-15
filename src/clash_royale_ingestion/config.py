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
    # Publicação encadeada (issue #44): logo depois da coleta, no mesmo processo (um único despertar do Neon),
    # publica só os jogadores consultados. Exige o bucket público e o segredo da pseudonimização.
    publish_after_collect: bool = False
    # Disjuntor da coleta (issue #63, só no modo `on`): encerra a rodada depois de tantas falhas seguidas da API; 0 desliga.
    api_outage_threshold: int = 5
    public_bucket: str | None = None
    pseudonym_secret: str | None = None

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

        try:
            limite_disjuntor = int(os.environ.get("API_OUTAGE_THRESHOLD", cls.api_outage_threshold))
        except ValueError:
            limite_disjuntor = -1
        if limite_disjuntor < 0:
            raise RuntimeError("API_OUTAGE_THRESHOLD inválido (use um inteiro, 0 desliga)")

        encadear = os.environ.get("PUBLISH_AFTER_COLLECT", "").strip().lower() in ("1", "true", "on", "yes")
        bucket_publico = os.environ.get("PUBLIC_BUCKET") or None
        segredo = os.environ.get("PSEUDONYM_SECRET") or None
        if encadear and not (bucket_publico and segredo):
            raise RuntimeError("PUBLISH_AFTER_COLLECT exige PUBLIC_BUCKET e PSEUDONYM_SECRET")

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
            publish_after_collect=encadear,
            api_outage_threshold=limite_disjuntor,
            public_bucket=bucket_publico,
            pseudonym_secret=segredo,
        )
