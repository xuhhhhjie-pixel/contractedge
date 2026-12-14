"""Public container and editable-path metadata consumed by the public tools."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Adapter:
    case_id: str
    patchable_paths: tuple[str, ...]
    forbidden_paths: tuple[str, ...]
    image: str = ""
    image_digest: str = ""
    timeout_seconds: int = 0
    resources: dict[str, object] | None = None
