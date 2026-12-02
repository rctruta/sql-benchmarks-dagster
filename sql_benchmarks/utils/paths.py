"""Safe path joining utilities that prevent directory traversal."""
from pathlib import Path
from typing import Union


def safe_join(base: Union[str, Path], *parts: str) -> str:
    """Join ``parts`` under ``base`` and refuse traversal outside ``base``.

    Resolves both ``base`` and the joined target to guard against absolute path
    components, ``..`` segments, and symlink escapes, while preserving the
    caller's ``base`` prefix (e.g. ``/tmp`` vs ``/private/tmp`` on macOS).
    """
    base_path = Path(base)
    base_resolved = base_path.resolve()
    target_resolved = Path(base_resolved, *parts).resolve()
    if not target_resolved.is_relative_to(base_resolved):
        raise ValueError(f"Path '{target_resolved}' escapes base directory '{base_resolved}'")
    return str(base_path / target_resolved.relative_to(base_resolved))
