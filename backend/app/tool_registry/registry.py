"""
registry.py

Central tool registry for MeloFa. `ToolRegistry` dynamically discovers all
LangChain tools defined under the `tool_registry` package's sub-packages
(e.g. `local_system_tools`) and exposes them as a flat list that
`MeloFaOrchestrator` can bind to its agent/model.

Discovery works by walking each configured sub-package, importing every
module found there, and collecting any module-level attribute that is a
LangChain `BaseTool` instance (this covers both classes built with
`BaseTool` subclasses and functions wrapped with the `@tool` decorator,
since the decorator produces a `BaseTool` instance under the hood).
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from types import ModuleType
from typing import Dict, List, Sequence

from langchain_core.tools import BaseTool

logger = logging.getLogger(__name__)

# Sub-packages (relative to this package) that are scanned for tools.
# Add new tool categories here as they are introduced, e.g.
# "web_tools", "database_tools", etc.
DEFAULT_TOOL_PACKAGES: Sequence[str] = (
    "backend.app.tool_registry.local_system_tools",
)


class ToolRegistryError(Exception):
    """Raised when tool discovery or loading fails in an unrecoverable way."""


class ToolRegistry:
    """Discovers and provides LangChain tools for the MeloFa orchestrator.

    The registry scans a configurable set of Python packages, imports each
    module it finds, and collects every `BaseTool` instance defined at
    module level. This lets new tools be added simply by dropping a new
    module into one of the scanned packages -- no manual registration
    required.

    Attributes:
        tool_packages: The dotted package paths that are scanned for tools.
    """

    def __init__(
        self,
        tool_packages: Sequence[str] = DEFAULT_TOOL_PACKAGES,
        fail_fast: bool = False,
    ) -> None:
        """Initialize the registry.

        Args:
            tool_packages: Dotted paths of packages to scan for tools.
            fail_fast: If True, a single module import/scan failure raises
                a `ToolRegistryError` immediately. If False (default),
                the failing module is logged and skipped so one broken
                tool module doesn't take down the whole assistant.
        """
        self.tool_packages: Sequence[str] = tool_packages
        self.fail_fast: bool = fail_fast
        self._tools_by_name: Dict[str, BaseTool] = {}
        self._loaded: bool = False

    def get_tools(self, refresh: bool = False) -> List[BaseTool]:
        """Return the list of available tools, loading them if needed.

        Args:
            refresh: If True, re-scan the configured packages even if tools
                were already loaded previously. Useful in dev/hot-reload
                scenarios.

        Returns:
            A list of `BaseTool` instances ready to be bound to an LLM or
            agent executor.
        """
        if refresh or not self._loaded:
            self._tools_by_name = self._discover_tools()
            self._loaded = True
        return list(self._tools_by_name.values())

    def get_tool(self, name: str) -> BaseTool:
        """Look up a single tool by its registered name.

        Args:
            name: The tool's `name` attribute (e.g. "read_local_file").

        Returns:
            The matching `BaseTool` instance.

        Raises:
            KeyError: If no tool with that name has been discovered.
        """
        if not self._loaded:
            self.get_tools()
        try:
            return self._tools_by_name[name]
        except KeyError:
            available = ", ".join(sorted(self._tools_by_name)) or "<none>"
            raise KeyError(
                f"No tool named '{name}' is registered. Available tools: {available}"
            ) from None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _discover_tools(self) -> Dict[str, BaseTool]:
        """Scan all configured packages and collect BaseTool instances.

        Returns:
            A mapping of tool name -> `BaseTool` instance, deduplicated by
            name (later discoveries override earlier ones of the same name,
            with a warning logged on collision).
        """
        discovered: Dict[str, BaseTool] = {}

        for package_path in self.tool_packages:
            try:
                package = importlib.import_module(package_path)
            except ImportError as exc:
                message = f"Could not import tool package '{package_path}': {exc}"
                if self.fail_fast:
                    raise ToolRegistryError(message) from exc
                logger.warning(message)
                continue

            for tool_instance in self._scan_package(package, package_path):
                if tool_instance.name in discovered:
                    logger.warning(
                        "Duplicate tool name '%s' found while scanning '%s'; "
                        "overriding previous registration.",
                        tool_instance.name,
                        package_path,
                    )
                discovered[tool_instance.name] = tool_instance

        return discovered

    def _scan_package(
        self, package: ModuleType, package_path: str
    ) -> List[BaseTool]:
        """Import every module in `package` and extract BaseTool instances.

        Args:
            package: The already-imported package module to scan.
            package_path: The dotted path of `package`, used for logging.

        Returns:
            All `BaseTool` instances found across the package's modules.
        """
        found: List[BaseTool] = []

        if not hasattr(package, "__path__"):
            # Not an actual package (e.g. a single module was passed in).
            found.extend(self._extract_tools(package))
            return found

        for module_info in pkgutil.iter_modules(package.__path__):
            module_name = f"{package_path}.{module_info.name}"
            try:
                module = importlib.import_module(module_name)
            except ImportError as exc:
                message = f"Could not import tool module '{module_name}': {exc}"
                if self.fail_fast:
                    raise ToolRegistryError(message) from exc
                logger.warning(message)
                continue

            found.extend(self._extract_tools(module))

        return found

    @staticmethod
    def _extract_tools(module: ModuleType) -> List[BaseTool]:
        """Collect all module-level `BaseTool` instances from `module`.

        Args:
            module: An imported module to inspect.

        Returns:
            A list of `BaseTool` instances defined at module level.
        """
        tools: List[BaseTool] = []
        for attr_name in dir(module):
            if attr_name.startswith("_"):
                continue
            attr_value = getattr(module, attr_name, None)
            if isinstance(attr_value, BaseTool):
                tools.append(attr_value)
        return tools


__all__ = ["ToolRegistry", "ToolRegistryError", "DEFAULT_TOOL_PACKAGES"]
