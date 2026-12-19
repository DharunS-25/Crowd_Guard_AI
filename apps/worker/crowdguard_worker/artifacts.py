"""Artifact hashing and manifest generation for completed worker runs."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable, Mapping


def artifact_metadata(name: str, path: str | Path, content_type: str) -> dict[str, object]:
    """Describe a file without loading a potentially large video into memory."""

    file_path = Path(path)
    digest = hashlib.sha256()
    size_bytes = 0
    with file_path.open("rb") as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
            size_bytes += len(chunk)
    return {
        "name": name,
        "sha256": digest.hexdigest(),
        "size_bytes": size_bytes,
        "content_type": content_type,
    }


def write_manifest(
    path: str | Path,
    *,
    analysis_id: str,
    run_id: str,
    artifacts: Iterable[Mapping[str, object]],
    schema_versions: Mapping[str, object],
) -> dict[str, object]:
    """Write deterministic integrity metadata for the run's non-manifest outputs.

    The manifest cannot contain its own content hash without a self-referential
    digest. Its own hash and size are stored alongside the other artifacts in
    the artifact repository.
    """

    entries = sorted((dict(item) for item in artifacts), key=lambda item: str(item["name"]))
    document: dict[str, object] = {
        "schema_version": "artifact_manifest.v1",
        "analysis_id": analysis_id,
        "run_id": run_id,
        "schema_versions": dict(schema_versions),
        "artifacts": entries,
    }
    target = Path(path)
    target.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return document
