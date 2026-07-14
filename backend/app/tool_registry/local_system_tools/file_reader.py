"""
file_reader.py

Provides a sandboxed, read-only file access tool for MeloFa's LangChain-based
orchestrator. The tool is intentionally restrictive: it will only ever read
files that resolve to a location inside a configured base directory, which
prevents path-traversal attacks (e.g. `../../etc/passwd`) and accidental
access to files outside the project sandbox.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from langchain_core.tools import tool

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# The directory that all file reads are sandboxed to. Defaults to the
# current project root but can be overridden via the MELOFA_FS_BASE_DIR
# environment variable (useful for tests or deployment-specific layouts).
_DEFAULT_BASE_DIR = Path(__file__).resolve().parents[4]
BASE_DIR: Path = Path(
    os.environ.get("MELOFA_FS_BASE_DIR", str(_DEFAULT_BASE_DIR))
).resolve()

# Hard cap on how many characters of file content are returned to the LLM,
# to avoid blowing out the context window on huge files.
MAX_CHARS: int = 20_000


class FileAccessError(Exception):
    """Raised when a requested file cannot be safely or successfully read."""


def _resolve_within_base(file_path: str, base_dir: Path = BASE_DIR) -> Path:
    """Resolve ``file_path`` relative to ``base_dir`` and verify containment.

    Args:
        file_path: A path (absolute or relative) supplied by the caller/LLM.
        base_dir: The sandbox root that the resolved path must live inside.

    Returns:
        The fully resolved, validated ``Path`` object.

    Raises:
        FileAccessError: If the resolved path escapes ``base_dir``, does not
            exist, is not a regular file, or cannot be accessed due to
            permission restrictions.
    """
    if not file_path or not file_path.strip():
        raise FileAccessError("file_path must be a non-empty string.")

    # Treat the incoming path as relative to base_dir unless it is already
    # absolute; either way we normalize it with resolve() to eliminate
    # '..' segments and symlink tricks before doing the containment check.
    candidate = Path(file_path)
    unresolved = candidate if candidate.is_absolute() else base_dir / candidate

    try:
        resolved = unresolved.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise FileAccessError(f"Could not resolve path '{file_path}': {exc}") from exc

    try:
        resolved.relative_to(base_dir)
    except ValueError:
        raise FileAccessError(
            f"Access denied: '{file_path}' resolves outside the permitted "
            f"base directory ({base_dir})."
        ) from None

    if not resolved.exists():
        raise FileAccessError(f"File not found: '{file_path}'.")

    if not resolved.is_file():
        raise FileAccessError(f"Path is not a regular file: '{file_path}'.")

    if not os.access(resolved, os.R_OK):
        raise FileAccessError(f"Permission denied when reading: '{file_path}'.")

    return resolved


def read_file_safely(
    file_path: str,
    base_dir: Path = BASE_DIR,
    max_chars: int = MAX_CHARS,
    encoding: str = "utf-8",
) -> str:
    """Read a file's text content after validating it is inside the sandbox.

    Args:
        file_path: Path to the file, relative to ``base_dir`` or absolute.
        base_dir: Sandbox root directory. Defaults to the module-level
            ``BASE_DIR``.
        max_chars: Maximum number of characters to return. Content longer
            than this is truncated with a trailing notice.
        encoding: Text encoding used to decode the file.

    Returns:
        The file's text content (possibly truncated).

    Raises:
        FileAccessError: On any validation failure, missing file, permission
            issue, or decoding error.
    """
    resolved = _resolve_within_base(file_path, base_dir=base_dir)

    try:
        content = resolved.read_text(encoding=encoding, errors="strict")
    except UnicodeDecodeError as exc:
        raise FileAccessError(
            f"Could not decode '{file_path}' as {encoding}. "
            "It may be a binary file."
        ) from exc
    except PermissionError as exc:
        raise FileAccessError(f"Permission denied when reading: '{file_path}'.") from exc
    except OSError as exc:
        raise FileAccessError(f"Failed to read '{file_path}': {exc}") from exc

    if len(content) > max_chars:
        content = (
            content[:max_chars]
            + f"\n\n[... truncated, file exceeds {max_chars} character limit ...]"
        )

    return content


@tool("read_local_file", return_direct=False)
def read_local_file(file_path: str) -> str:
    """Read and return the text content of a file within the project sandbox.

    Use this tool when you need to inspect the contents of a local file
    (e.g. source code, config, or a text document) that lives inside the
    permitted project directory. Paths outside the sandbox, non-existent
    files, directories, and unreadable/binary files are all rejected.

    Args:
        file_path: Relative (preferred) or absolute path to the target file.
            Relative paths are resolved against the configured base
            directory.

    Returns:
        The file's text content on success, or a human-readable error
        message prefixed with "Error:" on failure (so the calling LLM can
        react gracefully instead of the tool raising and breaking the
        agent loop).
    """
    try:
        return read_file_safely(file_path)
    except FileAccessError as exc:
        return f"Error: {exc}"
    except Exception as exc:  # noqa: BLE001 - last-resort guard for the agent loop
        return f"Error: Unexpected failure reading '{file_path}': {exc}"


__all__ = ["read_local_file", "read_file_safely", "FileAccessError", "BASE_DIR"]
