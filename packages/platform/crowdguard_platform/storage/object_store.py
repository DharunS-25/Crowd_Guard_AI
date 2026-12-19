"""Storage boundary used by the API and worker; callers pass generated keys."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence


class ObjectStoreError(RuntimeError):
    """Safe storage-layer error; provider details should stay in server logs."""


class ObjectStore(Protocol):
    def create_multipart_upload(self, key: str, *, content_type: str, checksum_algorithm: str = "SHA256") -> str: ...

    def presign_upload_part(
        self, key: str, upload_id: str, *, part_number: int, checksum_sha256: str, expires_in: int
    ) -> Mapping[str, Any]: ...

    def presign_put(
        self, key: str, *, content_type: str, checksum_sha256: str, expires_in: int
    ) -> Mapping[str, Any]: ...

    def list_parts(self, key: str, upload_id: str, *, page_size: int | None = None) -> list[dict[str, Any]]: ...

    def complete_multipart_upload(
        self, key: str, upload_id: str, parts: Sequence[Mapping[str, Any]]
    ) -> Mapping[str, Any]: ...

    def abort_multipart_upload(self, key: str, upload_id: str) -> None: ...

    def head(self, key: str) -> Mapping[str, Any]: ...

    def presign_get(self, key: str, *, expires_in: int, filename: str | None = None) -> Mapping[str, Any]: ...

    def get_to_file(self, key: str, path: Path) -> None: ...

    def put_file(self, key: str, path: Path, *, content_type: str) -> None: ...

    def delete_object(self, key: str) -> None: ...

    def delete_prefix(self, prefix: str) -> None: ...
