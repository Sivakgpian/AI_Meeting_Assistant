"""Object storage abstraction. Keys are opaque strings; objects are private by default and the
browser only ever receives short-lived presigned URLs."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol


@dataclass(slots=True)
class StoredObject:
    key: str
    size_bytes: int
    sha256: str | None = None
    content_type: str | None = None


class Storage(Protocol):
    def put_bytes(
        self, key: str, data: bytes, *, content_type: str | None = None
    ) -> StoredObject: ...

    def put_file(
        self, key: str, path: Path, *, content_type: str | None = None
    ) -> StoredObject: ...

    async def put_stream(
        self, key: str, chunks: AsyncIterator[bytes], *, content_type: str | None = None
    ) -> StoredObject:
        """Stream an upload of unknown length (multipart under the hood). Returns size + sha256."""
        ...

    def get_bytes(self, key: str) -> bytes: ...

    def download_to(self, key: str, path: Path) -> Path: ...

    def open_read(self, key: str) -> BinaryIO: ...

    def iter_bytes(self, key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]: ...

    def iter_range(
        self, key: str, start: int, end: int, chunk_size: int = 256 * 1024
    ) -> Iterator[bytes]:
        """Yield bytes [start, end] inclusive (for HTTP Range responses)."""
        ...

    def size(self, key: str) -> int: ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...

    def delete_prefix(self, prefix: str) -> int: ...

    def presigned_get_url(
        self, key: str, *, expires_s: int, filename: str | None = None
    ) -> str: ...
