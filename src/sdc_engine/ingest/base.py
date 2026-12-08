"""Abstract `IngestAdapter` protocol for external/GenAI mesh pipelines (Phase 2 hook)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class IngestResult:
    source_path: Path
    prepared_glb: Path
    source_kind: str
    converted_images: int = 0
    resized_images: int = 0
    warnings: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


class IngestAdapter(Protocol):
    """Contract implemented by Phase 2 GenAI adapters (e.g. Meshy v7 / Tripo P2)."""

    name: str

    def prepare(self, source: Path, out_dir: Path, *, max_texture_dim: int = 2048) -> IngestResult:
        """Normalize orientation, units, and embedded textures into a Hullyeah-safe PNG GLB."""
        ...
