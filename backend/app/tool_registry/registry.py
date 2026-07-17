"""
backend/app/tool_registry/registry.py

MeloFa Tool Registry
=====================
A production-ready, security-conscious tool registry for MeloFa's LangGraph-based
agent orchestrator. All tools are:

  * Defined with the LangChain `@tool` decorator for automatic schema generation.
  * Fully asynchronous (`async def`) so they never block the LangGraph event loop.
  * Wrapped in defensive try/except blocks -> tools NEVER raise. They always
    return a descriptive string, even on failure, so the agent can read the
    error and self-correct instead of crashing the whole workflow.
  * Path-sandboxed to `MELOFA_PROJECT_ROOT` (defaults to the current working
    directory) to prevent path traversal outside the project on macOS.

Usage
-----
    from backend.app.tool_registry.registry import ToolRegistry

    registry = ToolRegistry(project_root="/Users/me/Dev/MeloFa")
    tools = registry.get_tools()
    # -> pass `tools` straight into your LangGraph ToolNode / bind_tools call
"""

from __future__ import annotations

import ast
import asyncio
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Set

from langchain_core.tools import tool

try:
    import requests
    _HAS_REQUESTS = True
except ImportError:  # pragma: no cover - defensive, requests should be a std dep
    _HAS_REQUESTS = False


# --------------------------------------------------------------------------- #
# Global configuration & security helpers
# --------------------------------------------------------------------------- #

#: The single source of truth for "where is the project". Every file-touching
#: tool resolves paths relative to this and refuses to escape it.
PROJECT_ROOT: Path = Path(
    os.environ.get("MELOFA_PROJECT_ROOT", Path.cwd())
).resolve()

#: Directories we never want to walk into (noise, secrets, huge trees).
_IGNORED_DIR_NAMES: Set[str] = {
    ".git", "__pycache__", "node_modules", ".venv", "venv", "env",
    ".idea", ".vscode", ".pytest_cache", ".mypy_cache", "dist", "build",
    ".DS_Store",
}

#: Git subcommands MeloFa is allowed to run. Anything else is rejected.
_ALLOWED_GIT_SUBCOMMANDS: Set[str] = {"status", "diff", "show", "log", "branch"}

#: Hard cap on how much text we ever dump back to the LLM from a single tool
#: call, to keep the context window sane.
_MAX_OUTPUT_CHARS = 12000


def _safe_resolve(relative_or_absolute_path: str) -> Path:
    """
    Resolve a user/agent-supplied path against PROJECT_ROOT and guarantee the
    result does not escape the project sandbox (blocks '../../etc/passwd'
    style traversal attacks).

    Raises ValueError if the resolved path is outside PROJECT_ROOT.
    """
    candidate = (PROJECT_ROOT / relative_or_absolute_path).resolve() \
        if not Path(relative_or_absolute_path).is_absolute() \
        else Path(relative_or_absolute_path).resolve()

    if PROJECT_ROOT not in candidate.parents and candidate != PROJECT_ROOT:
        raise ValueError(
            f"Path '{relative_or_absolute_path}' resolves outside the MeloFa "
            f"project sandbox ({PROJECT_ROOT}). Operation blocked for safety."
        )
    return candidate


def _truncate(text: str, limit: int = _MAX_OUTPUT_CHARS) -> str:
    """Trim overly long tool output so it doesn't blow up the LLM context."""
    if len(text) <= limit:
        return text
    return (
        text[:limit]
        + f"\n\n...[output truncated — {len(text) - limit} more characters omitted]"
    )


# --------------------------------------------------------------------------- #
# 1. Advanced OS & Code Operations ("The Hands")
# --------------------------------------------------------------------------- #

@tool
async def read_local_file(file_path: str) -> str:
    """
    Read and return the full UTF-8 text content of a local file inside the
    MeloFa project sandbox.

    Use this whenever you need to inspect the current contents of a source
    file, config file, or log file before editing or reasoning about it.

    Args:
        file_path: Path to the file, relative to the project root (preferred)
            or absolute. Example: "backend/app/main.py".

    Returns:
        The file's text content as a string, or a descriptive error message
        beginning with "Error" if the file could not be read (e.g. it does
        not exist, is a directory, is binary/non-UTF-8, or is outside the
        project sandbox).
    """
    try:
        path = await asyncio.to_thread(_safe_resolve, file_path)
        if not await asyncio.to_thread(path.exists):
            return f"Error reading file: '{file_path}' does not exist."
        if await asyncio.to_thread(path.is_dir):
            return f"Error reading file: '{file_path}' is a directory, not a file."

        def _read() -> str:
            return path.read_text(encoding="utf-8")

        content = await asyncio.to_thread(_read)
        return _truncate(content)
    except UnicodeDecodeError:
        return f"Error reading file: '{file_path}' is not valid UTF-8 text (likely a binary file)."
    except ValueError as ve:
        return f"Error reading file: {ve}"
    except Exception as e:  # noqa: BLE001 - tools must never raise
        return f"Error reading file: {e}"


@tool
async def write_local_file(file_path: str, content: str) -> str:
    """
    Write (create or fully overwrite) a local file inside the MeloFa project
    sandbox with the given text content. Parent directories are created
    automatically if they do not exist.

    Use this when creating a brand-new file, or when you intend to replace
    the ENTIRE contents of an existing file. For small, targeted edits to an
    existing file, prefer `patch_local_file` instead so you don't
    accidentally destroy unrelated code.

    Args:
        file_path: Path to the file to write, relative to the project root
            (preferred) or absolute. Example: "backend/app/utils/helpers.py".
        content: The full text content to write into the file, overwriting
            any existing content.

    Returns:
        A confirmation message with the number of bytes written, or a
        descriptive error message beginning with "Error" on failure.
    """
    try:
        path = await asyncio.to_thread(_safe_resolve, file_path)

        def _write() -> int:
            path.parent.mkdir(parents=True, exist_ok=True)
            return path.write_text(content, encoding="utf-8")

        bytes_written = await asyncio.to_thread(_write)
        return f"Successfully wrote {bytes_written} characters to '{file_path}'."
    except ValueError as ve:
        return f"Error writing file: {ve}"
    except Exception as e:  # noqa: BLE001
        return f"Error writing file: {e}"


@tool
async def patch_local_file(file_path: str, search_string: str, replace_string: str) -> str:
    """
    Perform a targeted find-and-replace patch on an existing local file,
    WITHOUT rewriting the rest of the file. This is the safest and preferred
    way to make small, surgical code edits (e.g. fixing a bug, renaming a
    variable, changing one function body) because it leaves everything else
    in the file untouched.

    The `search_string` must match EXACTLY ONE location in the file (exact,
    case-sensitive, whitespace-sensitive substring match). If it matches zero
    times or more than once, the patch is rejected and no changes are made,
    so you can adjust `search_string` to be more specific and try again.

    Args:
        file_path: Path to the file to patch, relative to the project root
            (preferred) or absolute.
        search_string: The exact block of existing text to find in the file.
            Include enough surrounding context (e.g. a full function
            signature or a few lines) to make it uniquely identifiable.
        replace_string: The exact text that should replace `search_string`.

    Returns:
        A confirmation message describing the patch that was applied, or a
        descriptive error message beginning with "Error" if the patch could
        not be safely applied.
    """
    try:
        path = await asyncio.to_thread(_safe_resolve, file_path)
        if not await asyncio.to_thread(path.exists):
            return f"Error patching file: '{file_path}' does not exist."

        def _read() -> str:
            return path.read_text(encoding="utf-8")

        original = await asyncio.to_thread(_read)
        occurrences = original.count(search_string)

        if occurrences == 0:
            return (
                f"Error patching file: search_string was not found in '{file_path}'. "
                "No changes were made. Double-check whitespace/indentation and try again."
            )
        if occurrences > 1:
            return (
                f"Error patching file: search_string matched {occurrences} locations in "
                f"'{file_path}', which is ambiguous. No changes were made. Please provide "
                "more surrounding context to uniquely identify a single location."
            )

        patched = original.replace(search_string, replace_string, 1)

        def _write() -> None:
            path.write_text(patched, encoding="utf-8")

        await asyncio.to_thread(_write)
        return (
            f"Successfully patched '{file_path}': replaced 1 occurrence "
            f"({len(search_string)} chars) with {len(replace_string)} chars of new content."
        )
    except ValueError as ve:
        return f"Error patching file: {ve}"
    except Exception as e:  # noqa: BLE001
        return f"Error patching file: {e}"


@tool
async def list_directory_tree(dir_path: str = ".") -> str:
    """
    Recursively scan a directory inside the MeloFa project sandbox and return
    a clean, indented ASCII tree of its file/folder structure (similar to the
    Unix `tree` command). Automatically skips noisy/irrelevant directories
    like .git, node_modules, __pycache__, and virtual environments.

    Use this to orient yourself in the codebase, discover file names before
    calling `read_local_file`, or verify a file/folder was created correctly.

    Args:
        dir_path: The directory to scan, relative to the project root
            (default: "." for the whole project root).

    Returns:
        A formatted text tree of the directory structure, or a descriptive
        error message beginning with "Error" on failure.
    """
    try:
        root = await asyncio.to_thread(_safe_resolve, dir_path)
        if not await asyncio.to_thread(root.exists):
            return f"Error listing directory: '{dir_path}' does not exist."
        if not await asyncio.to_thread(root.is_dir):
            return f"Error listing directory: '{dir_path}' is a file, not a directory."

        lines: List[str] = [f"{root.name or str(root)}/"]

        def _walk(current: Path, prefix: str) -> None:
            try:
                entries = sorted(
                    [e for e in current.iterdir() if e.name not in _IGNORED_DIR_NAMES],
                    key=lambda e: (e.is_file(), e.name.lower()),
                )
            except PermissionError:
                lines.append(f"{prefix}└── [permission denied]")
                return

            for idx, entry in enumerate(entries):
                is_last = idx == len(entries) - 1
                connector = "└── " if is_last else "├── "
                suffix = "/" if entry.is_dir() else ""
                lines.append(f"{prefix}{connector}{entry.name}{suffix}")
                if entry.is_dir():
                    extension = "    " if is_last else "│   "
                    _walk(entry, prefix + extension)

        await asyncio.to_thread(_walk, root, "")
        return _truncate("\n".join(lines))
    except ValueError as ve:
        return f"Error listing directory: {ve}"
    except Exception as e:  # noqa: BLE001
        return f"Error listing directory: {e}"


# --------------------------------------------------------------------------- #
# 2. Web & Knowledge Retrieval ("The Eyes")
# --------------------------------------------------------------------------- #

@tool
async def web_search_duckduckgo(query: str) -> str:
    """
    Search the public web using DuckDuckGo's HTML endpoint (no API key, no
    rate-limit headaches). Returns the top results as a numbered list of
    titles, URLs, and short snippets.

    Use this whenever you need up-to-date information, documentation, or
    facts that are not already available locally in the project files.

    Args:
        query: The search query string, e.g. "LangGraph checkpointer sqlite example".

    Returns:
        A formatted list of up to 5 search results (title, URL, snippet), or
        a descriptive error message beginning with "Error" on failure.
    """
    if not _HAS_REQUESTS:
        return "Error performing web search: the 'requests' package is not installed."
    try:
        def _search() -> str:
            resp = requests.post(
                "https://html.duckduckgo.com/html/",
                data={"q": query},
                headers={"User-Agent": "Mozilla/5.0 (MeloFa Agent)"},
                timeout=10,
            )
            resp.raise_for_status()
            html = resp.text

            # Extract result blocks: title+link and snippet, via lightweight regex
            # (kept dependency-free rather than requiring bs4).
            link_pattern = re.compile(
                r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL
            )
            snippet_pattern = re.compile(
                r'class="result__snippet"[^>]*>(.*?)</a>', re.DOTALL
            )

            def _clean(raw: str) -> str:
                return re.sub(r"<[^>]+>", "", raw).strip()

            links = link_pattern.findall(html)
            snippets = snippet_pattern.findall(html)

            if not links:
                return "No results found for this query."

            results = []
            for i, (url, title) in enumerate(links[:5]):
                title_clean = _clean(title)
                snippet_clean = _clean(snippets[i]) if i < len(snippets) else ""
                results.append(f"{i + 1}. {title_clean}\n   URL: {url}\n   {snippet_clean}")

            return "\n\n".join(results)

        result_text = await asyncio.to_thread(_search)
        return _truncate(result_text)
    except requests.exceptions.RequestException as re_err:
        return f"Error performing web search: network error - {re_err}"
    except Exception as e:  # noqa: BLE001
        return f"Error performing web search: {e}"


@tool
async def fetch_webpage_content(url: str) -> str:
    """
    Download a webpage at the given URL, strip out HTML tags/scripts/styles,
    and return clean, readable, roughly-markdown-formatted plain text.

    Use this after `web_search_duckduckgo` to read the full content of a
    promising result, or whenever the user/agent provides a direct URL that
    needs to be read.

    Args:
        url: The full URL to fetch, including scheme (e.g. "https://example.com/docs").

    Returns:
        The cleaned, readable text content of the page, or a descriptive
        error message beginning with "Error" on failure.
    """
    if not _HAS_REQUESTS:
        return "Error fetching webpage: the 'requests' package is not installed."
    if not re.match(r"^https?://", url):
        return "Error fetching webpage: URL must start with http:// or https://"

    try:
        def _fetch_and_clean() -> str:
            resp = requests.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 (MeloFa Agent)"},
                timeout=10,
            )
            resp.raise_for_status()
            html = resp.text

            # Strip script/style blocks entirely, then all remaining tags.
            html = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html, flags=re.DOTALL | re.IGNORECASE)
            text = re.sub(r"<[^>]+>", "\n", html)
            # Collapse excessive whitespace/blank lines for readability.
            text = re.sub(r"[ \t]+", " ", text)
            text = re.sub(r"\n\s*\n+", "\n\n", text)
            return text.strip()

        content = await asyncio.to_thread(_fetch_and_clean)
        if not content:
            return f"Fetched '{url}' successfully, but no readable text content was found."
        return _truncate(content)
    except requests.exceptions.RequestException as re_err:
        return f"Error fetching webpage: network error - {re_err}"
    except Exception as e:  # noqa: BLE001
        return f"Error fetching webpage: {e}"


# --------------------------------------------------------------------------- #
# 3. "MeloFa" Signature Tools ("The Mind" - Exclusive & Unique)
# --------------------------------------------------------------------------- #

def _cyclomatic_complexity(func_node: ast.AST) -> int:
    """
    Compute a lightweight cyclomatic-complexity-style score for a single
    function/method AST node. Starts at 1 and adds 1 for every branching
    construct encountered (if/for/while/except/boolop/with/assert/ternary).
    """
    complexity = 1
    for node in ast.walk(func_node):
        if isinstance(node, (ast.If, ast.For, ast.While, ast.Try, ast.With,
                              ast.Assert, ast.IfExp)):
            complexity += 1
        elif isinstance(node, ast.BoolOp):
            complexity += max(len(node.values) - 1, 1)
        elif isinstance(node, (ast.ExceptHandler,)):
            complexity += 1
    return complexity


@tool
async def melofa_code_health_analyzer(file_path: str) -> str:
    """
    [MeloFa Signature Tool] Statically analyze a Python file using Python's
    built-in `ast` module (no heavy external dependencies) and report on its
    code health: syntax validity, imported packages, top-level class/function
    definitions, and a per-function cyclomatic-complexity/maintainability
    score.

    Use this before refactoring a file, when reviewing code quality, or when
    deciding whether a function needs to be broken down (high complexity
    scores, e.g. > 10, indicate a function that is hard to maintain and test).

    Args:
        file_path: Path to the Python (.py) file to analyze, relative to the
            project root (preferred) or absolute.

    Returns:
        A structured text report covering syntax status, imports, definitions,
        and complexity scores, or a descriptive error message beginning with
        "Error" if the file could not be analyzed (e.g. syntax error, missing
        file, non-Python file).
    """
    try:
        path = await asyncio.to_thread(_safe_resolve, file_path)
        if not await asyncio.to_thread(path.exists):
            return f"Error analyzing file: '{file_path}' does not exist."
        if path.suffix != ".py":
            return f"Error analyzing file: '{file_path}' is not a Python (.py) file."

        def _read() -> str:
            return path.read_text(encoding="utf-8")

        source = await asyncio.to_thread(_read)

        try:
            tree = ast.parse(source, filename=str(path))
        except SyntaxError as se:
            return (
                f"Syntax Error in '{file_path}' at line {se.lineno}, column {se.offset}: "
                f"{se.msg}. Fix this before further analysis is possible."
            )

        imports: List[str] = []
        classes: List[str] = []
        functions_report: List[str] = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                imports.extend(f"{module}.{alias.name}" for alias in node.names)
            elif isinstance(node, ast.ClassDef):
                classes.append(node.name)

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                score = _cyclomatic_complexity(node)
                verdict = (
                    "OK" if score <= 5 else
                    "MODERATE - consider simplifying" if score <= 10 else
                    "HIGH - refactor recommended"
                )
                async_tag = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
                functions_report.append(
                    f"  - {async_tag}def {node.name}() [line {node.lineno}] "
                    f"complexity={score} ({verdict})"
                )

        line_count = len(source.splitlines())
        import_lines = [f"  - {imp}" for imp in sorted(set(imports))] or ["  (none)"]
        class_lines = [f"  - {c}" for c in classes] or ["  (none)"]
        function_lines = functions_report or ["  (none)"]

        report_lines = [
            f"Code Health Report: {file_path}",
            "=" * 50,
            "Syntax: VALID",
            f"Total lines: {line_count}",
            "",
            f"Imports ({len(imports)}):",
            *import_lines,
            "",
            f"Top-level classes ({len(classes)}):",
            *class_lines,
            "",
            f"Functions/methods ({len(functions_report)}):",
            *function_lines,
        ]
        return _truncate("\n".join(report_lines))
    except ValueError as ve:
        return f"Error analyzing file: {ve}"
    except Exception as e:  # noqa: BLE001
        return f"Error analyzing file: {e}"


@tool
async def melofa_dependency_mapper() -> str:
    """
    [MeloFa Signature Tool] Scan every Python file inside the project's
    `backend/` directory, parse their import statements using the `ast`
    module, and build a textual dependency map showing which internal
    modules import which other internal modules.

    Use this to understand the overall architecture of the codebase, find
    circular dependencies, or figure out the "blast radius" of changing a
    given module before you edit it.

    Args:
        (none)

    Returns:
        A textual dependency map grouped by module, or a descriptive error
        message beginning with "Error" on failure (e.g. no backend/ folder
        found).
    """
    try:
        backend_dir = await asyncio.to_thread(_safe_resolve, "backend")
        if not await asyncio.to_thread(backend_dir.exists):
            return "Error mapping dependencies: no 'backend/' directory found in the project root."

        def _collect_py_files() -> List[Path]:
            files = []
            for p in backend_dir.rglob("*.py"):
                if not any(part in _IGNORED_DIR_NAMES for part in p.parts):
                    files.append(p)
            return files

        py_files = await asyncio.to_thread(_collect_py_files)
        if not py_files:
            return "Error mapping dependencies: no Python files found under 'backend/'."

        # Build a set of internal module dotted-names so we can distinguish
        # internal (project) imports from external (third-party) imports.
        internal_modules: Set[str] = set()
        for f in py_files:
            rel = f.relative_to(PROJECT_ROOT).with_suffix("")
            internal_modules.add(".".join(rel.parts))

        dependency_map: Dict[str, Set[str]] = {}

        def _analyze(f: Path) -> None:
            rel = f.relative_to(PROJECT_ROOT).with_suffix("")
            module_name = ".".join(rel.parts)
            try:
                tree = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
            except (SyntaxError, UnicodeDecodeError):
                dependency_map.setdefault(module_name, set())
                return

            deps: Set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if any(alias.name.startswith(m) for m in internal_modules):
                            deps.add(alias.name)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if any(node.module.startswith(m) for m in internal_modules) or node.level > 0:
                        deps.add(node.module)
            dependency_map[module_name] = deps

        for f in py_files:
            await asyncio.to_thread(_analyze, f)

        lines = ["MeloFa Backend Dependency Map", "=" * 50]
        for module_name in sorted(dependency_map):
            deps = dependency_map[module_name]
            lines.append(f"\n{module_name}")
            if deps:
                for d in sorted(deps):
                    lines.append(f"  -> depends on: {d}")
            else:
                lines.append("  (no internal dependencies detected)")

        return _truncate("\n".join(lines))
    except ValueError as ve:
        return f"Error mapping dependencies: {ve}"
    except Exception as e:  # noqa: BLE001
        return f"Error mapping dependencies: {e}"


@tool
async def melofa_git_companion(command: str) -> str:
    """
    [MeloFa Signature Tool] A safe, restricted wrapper around read-only git
    commands, letting the agent review the current state of the repository
    (e.g. before proposing a commit) WITHOUT ever risking a destructive git
    operation.

    Only the following subcommands are permitted: "status", "diff", "show",
    "log", "branch". Any other subcommand (e.g. "push", "reset --hard",
    "checkout", "rm") is rejected and not executed, to protect the user's
    repository from accidental data loss.

    Args:
        command: The full git command to run, exactly as you'd type it in a
            terminal, e.g. "git status", "git diff backend/app/main.py",
            "git show HEAD~1", or "git log -5 --oneline".

    Returns:
        The stdout/stderr output of the git command, or a descriptive error
        message beginning with "Error" if the command was rejected or failed.
    """
    try:
        tokens = shlex.split(command)
        if not tokens:
            return "Error running git command: empty command string."
        if tokens[0] == "git":
            tokens = tokens[1:]
        if not tokens:
            return "Error running git command: no subcommand specified after 'git'."

        subcommand = tokens[0]
        if subcommand not in _ALLOWED_GIT_SUBCOMMANDS:
            return (
                f"Error running git command: '{subcommand}' is not an allowed subcommand. "
                f"MeloFa only permits read-only git operations: "
                f"{', '.join(sorted(_ALLOWED_GIT_SUBCOMMANDS))}."
            )

        def _run() -> subprocess.CompletedProcess:
            return subprocess.run(
                ["git", *tokens],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                timeout=15,
            )

        result = await asyncio.to_thread(_run)

        output_parts = []
        if result.stdout:
            output_parts.append(result.stdout.strip())
        if result.stderr:
            output_parts.append(f"[stderr]\n{result.stderr.strip()}")

        if not output_parts:
            return f"Command 'git {' '.join(tokens)}' ran successfully with no output " \
                   f"(exit code {result.returncode})."

        combined = "\n\n".join(output_parts)
        return _truncate(combined)
    except FileNotFoundError:
        return "Error running git command: git executable not found. Is git installed on this Mac?"
    except subprocess.TimeoutExpired:
        return "Error running git command: the command timed out after 15 seconds."
    except Exception as e:  # noqa: BLE001
        return f"Error running git command: {e}"


# --------------------------------------------------------------------------- #
# Tool Registry
# --------------------------------------------------------------------------- #

class ToolRegistry:
    """
    Central registry that assembles the full MeloFa toolset for injection
    into the LangGraph orchestrator (e.g. via `llm.bind_tools(...)` or a
    `ToolNode(...)`).

    Example:
        registry = ToolRegistry(project_root="/Users/me/Dev/MeloFa")
        tools = registry.get_tools()
    """

    def __init__(self, project_root: Optional[str] = None) -> None:
        """
        Args:
            project_root: Optional override for the sandbox root directory.
                If provided, all file/dependency/git tools will operate
                relative to this path instead of the MELOFA_PROJECT_ROOT
                environment variable / current working directory.
        """
        global PROJECT_ROOT
        if project_root:
            PROJECT_ROOT = Path(project_root).resolve()

    def get_tools(self) -> List:
        """
        Return the complete list of MeloFa tools, ready to be bound to an
        LLM or wired into a LangGraph ToolNode.
        """
        return [
            # --- Advanced OS & Code Operations ---
            read_local_file,
            write_local_file,
            patch_local_file,
            list_directory_tree,
            # --- Web & Knowledge Retrieval ---
            web_search_duckduckgo,
            fetch_webpage_content,
            # --- MeloFa Signature Tools ---
            melofa_code_health_analyzer,
            melofa_dependency_mapper,
            melofa_git_companion,
        ]

    def get_tool_names(self) -> List[str]:
        """Convenience helper: return just the names of all registered tools."""
        return [t.name for t in self.get_tools()]


__all__ = ["ToolRegistry", "PROJECT_ROOT"]