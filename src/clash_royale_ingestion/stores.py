"""Acesso a objetos (bronze e bucket público) atrás de uma interface pequena, para o job ser testável sem GCS."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, Protocol


class Store(Protocol):
    def list(self, prefix: str) -> Iterator[str]: ...
    def read(self, name: str) -> bytes: ...
    def read_if_exists(self, name: str) -> tuple[bytes, dict[str, str]] | None:
        """(conteúdo, metadados personalizados) ou None se o objeto não existe."""
        ...
    def write(self, name: str, data: bytes, *, content_type: str, cache_control: str | None, metadata: dict[str, str]) -> None: ...
    def delete(self, name: str) -> None: ...


class GcsStore:
    def __init__(self, bucket: str):
        from google.cloud import storage

        self._bucket = storage.Client().bucket(bucket)

    def list(self, prefix: str) -> Iterator[str]:
        for blob in self._bucket.client.list_blobs(self._bucket, prefix=prefix):
            yield blob.name

    def read(self, name: str) -> bytes:
        return self._bucket.blob(name).download_as_bytes()

    def read_if_exists(self, name: str) -> tuple[bytes, dict[str, str]] | None:
        blob = self._bucket.get_blob(name)
        if blob is None:
            return None
        return blob.download_as_bytes(), dict(blob.metadata or {})

    def write(self, name: str, data: bytes, *, content_type: str, cache_control: str | None, metadata: dict[str, str]) -> None:
        blob = self._bucket.blob(name)
        blob.cache_control = cache_control
        blob.metadata = metadata
        blob.upload_from_string(data, content_type=content_type)

    def delete(self, name: str) -> None:
        self._bucket.blob(name).delete()


@dataclass
class MemoryStore:
    """Armazenamento em memória, para os testes."""

    objetos: dict[str, tuple[bytes, dict[str, str]]] = field(default_factory=dict)
    escritas: list[str] = field(default_factory=list)
    falhar_na_leitura: set[str] = field(default_factory=set)

    def put(self, name: str, data: bytes, metadata: dict[str, str] | None = None) -> None:
        self.objetos[name] = (data, metadata or {})

    def list(self, prefix: str) -> Iterator[str]:
        yield from sorted(n for n in self.objetos if n.startswith(prefix))

    def read(self, name: str) -> bytes:
        if name in self.falhar_na_leitura:
            raise OSError(f"falha simulada ao ler {name}")
        return self.objetos[name][0]

    def read_if_exists(self, name: str):
        item = self.objetos.get(name)
        return None if item is None else (item[0], dict(item[1]))

    def write(self, name: str, data: bytes, *, content_type: str, cache_control: str | None, metadata: dict[str, str]) -> None:
        self.objetos[name] = (data, dict(metadata))
        self.escritas.append(name)

    def delete(self, name: str) -> None:
        self.objetos.pop(name, None)
