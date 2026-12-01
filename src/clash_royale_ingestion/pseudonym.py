"""Pseudonimização dos jogadores que aparecem nas linhas do CSV público (decisão de 2026-12-01).

Tags de adversários e parceiros viram um identificador estável derivado por HMAC-SHA256 com um segredo
que só a ingestão conhece: um hash simples seria reversível por força bruta, porque o espaço de tags é
pequeno. O segredo precisa ser mantido; se mudar, os identificadores de linhas novas deixam de bater com
os antigos (e o `battle_id`, que também deriva dele, deixa de deduplicar as linhas antigas).
"""
from __future__ import annotations

import hashlib
import hmac

from .tags import normalize_tag

TAMANHO_MIN_SEGREDO = 16


class Pseudonymizer:
    def __init__(self, secret: str):
        if len(secret) < TAMANHO_MIN_SEGREDO:
            raise ValueError(f"segredo de pseudonimização curto demais (mínimo {TAMANHO_MIN_SEGREDO} caracteres)")
        self._chave = secret.encode()

    def digest(self, texto: str) -> str:
        """16 caracteres hexadecimais (64 bits): colisão desprezível para milhões de jogadores."""
        return hmac.new(self._chave, texto.encode(), hashlib.sha256).hexdigest()[:16]

    def tag(self, tag: str) -> str:
        """Identificador estável de uma tag (a mesma tag dá sempre o mesmo valor)."""
        return self.digest("tag|" + normalize_tag(tag))
