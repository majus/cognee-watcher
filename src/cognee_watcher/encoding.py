"""Encode a filesystem path relative to the watched root into a stable upload name.

Two-step bijection:
  1. Escape literal `_` in the source path as `_U` (a sequence that never
     appears in raw output of step 2).
  2. Replace `/` with `__`.

Decoding reverses the two steps. The resulting names are flat (no slashes) and
collision-free for any POSIX path.
"""

from __future__ import annotations

from pathlib import PurePosixPath


def encode(relative_path: str | PurePosixPath) -> str:
    """Encode a POSIX relative path (no leading slash) into a flat upload name."""
    rel = str(relative_path).lstrip("/")
    if not rel:
        raise ValueError("relative_path must not be empty")
    return rel.replace("_", "_U").replace("/", "__")


def decode(name: str) -> str:
    """Inverse of :func:`encode`. Returns the original POSIX relative path."""
    if not name:
        raise ValueError("name must not be empty")
    return name.replace("__", "/").replace("_U", "_")


def relpath_to_name(absolute_path: str, watch_root: str) -> str:
    """Compute the upload name for an absolute path under ``watch_root``."""
    abs_p = PurePosixPath(absolute_path)
    root_p = PurePosixPath(watch_root)
    try:
        rel = abs_p.relative_to(root_p)
    except ValueError as e:
        raise ValueError(f"{absolute_path!r} is not inside {watch_root!r}") from e
    return encode(str(rel))
