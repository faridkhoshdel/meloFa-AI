"""
MeloFa LangGraph orchestrator.

This module gives MeloFa a persistent, multi-channel "brain" on top of
LangGraph. The graph carries more than chat messages: it preserves codebase
anchors, tool-failure lessons, project lifecycle state, and general metadata in
SQLite checkpoints keyed by ``thread_id``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import tools_condition
from typing_extensions import Annotated, TypedDict

try:  # Optional until the deployment installs langgraph-checkpoint-sqlite.
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
except ImportError:  # pragma: no cover - exercised only when dependency missing.
    AsyncSqliteSaver = None  # type: ignore[assignment]


logger = logging.getLogger("MeloFa.Orchestrator")

DEFAULT_MEMORY_FILENAME = ".melofa_memory.db"
DEFAULT_PROJECT_NAME = "MeloFa"
MAX_LESSONS = 50
MAX_ANCHORS_IN_PROMPT = 15
MAX_PROMPT_SECTION_CHARS = 5000
MAX_TOOL_OUTPUT_CHARS = 12000


class CodebaseAnchor(TypedDict, total=False):
    """Persistent summary of one file MeloFa has interacted with."""

    path: str
    sha256: str
    size_bytes: int
    modified_at: str
    touched_at: str
    last_tool: str
    status: str
    summary: str


class CognitiveLesson(TypedDict, total=False):
    """One tool-failure lesson that should influence future reasoning."""

    timestamp: str
    tool: str
    args: str
    failure: str
    lesson: str


class ProjectLifecycle(TypedDict, total=False):
    """Milestone and backlog memory for one project."""

    done_steps: List[str]
    pending_steps: List[str]
    updated_at: str


def _now_iso() -> str:
    """Return a compact UTC timestamp suitable for persisted state."""

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _stable_signature(value: Any) -> str:
    """Create a deterministic signature used for de-duplication."""

    try:
        return json.dumps(value, sort_keys=True, default=str, ensure_ascii=True)
    except TypeError:
        return str(value)


def _dedupe_keep_order(values: Iterable[Any]) -> List[Any]:
    """Return values with duplicates removed while preserving first occurrence."""

    seen = set()
    deduped: List[Any] = []
    for value in values:
        signature = _stable_signature(value)
        if signature in seen:
            continue
        seen.add(signature)
        deduped.append(value)
    return deduped


def _truncate_text(value: Any, limit: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    """Convert ``value`` to text and cap it to a safe context size."""

    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, default=str, ensure_ascii=True, indent=2)
        except TypeError:
            text = str(value)

    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"\n\n...[truncated {len(text) - limit} chars]"


def _merge_dicts(left: Optional[Dict[str, Any]], right: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Reducer: shallow-merge dictionaries, recursively merging nested dicts."""

    merged: Dict[str, Any] = dict(left or {})
    for key, value in (right or {}).items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            nested = dict(existing)
            nested.update(value)
            merged[key] = nested
        else:
            merged[key] = value
    return merged


def _merge_codebase_anchors(
    left: Optional[Dict[str, CodebaseAnchor]],
    right: Optional[Dict[str, CodebaseAnchor]],
) -> Dict[str, CodebaseAnchor]:
    """Reducer: merge file anchors by path, preferring newest incoming fields."""

    merged: Dict[str, CodebaseAnchor] = dict(left or {})
    for path, anchor in (right or {}).items():
        existing = dict(merged.get(path, {}))
        existing.update(anchor)
        merged[path] = existing  # type: ignore[assignment]
    return merged


def _merge_cognitive_lessons(
    left: Optional[List[CognitiveLesson]],
    right: Optional[List[CognitiveLesson]],
) -> List[CognitiveLesson]:
    """Reducer: append unique lessons and retain the most recent entries."""

    lessons = _dedupe_keep_order([*(left or []), *(right or [])])
    return lessons[-MAX_LESSONS:]  # type: ignore[return-value]


def _merge_project_states(
    left: Optional[Dict[str, ProjectLifecycle]],
    right: Optional[Dict[str, ProjectLifecycle]],
) -> Dict[str, ProjectLifecycle]:
    """Reducer: merge project lifecycle maps without losing milestone history."""

    merged: Dict[str, ProjectLifecycle] = dict(left or {})
    for project_name, incoming in (right or {}).items():
        existing = dict(merged.get(project_name, {}))

        done_steps = _dedupe_keep_order(
            [*(existing.get("done_steps") or []), *(incoming.get("done_steps") or [])]
        )
        pending_steps = _dedupe_keep_order(
            [*(existing.get("pending_steps") or []), *(incoming.get("pending_steps") or [])]
        )
        done_signatures = {_stable_signature(step) for step in done_steps}
        pending_steps = [
            step for step in pending_steps if _stable_signature(step) not in done_signatures
        ]

        existing.update(incoming)
        existing["done_steps"] = done_steps[-100:]  # type: ignore[assignment]
        existing["pending_steps"] = pending_steps[-50:]  # type: ignore[assignment]
        existing["updated_at"] = incoming.get("updated_at") or existing.get("updated_at") or _now_iso()
        merged[project_name] = existing  # type: ignore[assignment]
    return merged


class MeloFaState(TypedDict, total=False):
    """
    LangGraph state for MeloFa's persistent cognitive architecture.

    Every key is checkpointed by LangGraph. Reducers define how repeated graph
    invocations and node writes combine with previously saved thread state.
    """

    messages: Annotated[List[AnyMessage], add_messages]
    context: Annotated[Dict[str, Any], _merge_dicts]
    metadata: Annotated[Dict[str, Any], _merge_dicts]
    codebase_anchors: Annotated[Dict[str, CodebaseAnchor], _merge_codebase_anchors]
    cognitive_lessons: Annotated[List[CognitiveLesson], _merge_cognitive_lessons]
    project_states: Annotated[Dict[str, ProjectLifecycle], _merge_project_states]
    active_project: str
    final_response: str


# Backward-compatible alias for older imports.
AgentState = MeloFaState


class MeloFaOrchestrator:
    """
    Persistent LangGraph brain for MeloFa.

    The orchestrator lazily opens an ``AsyncSqliteSaver`` on first execution,
    compiles the graph with that checkpointer, and persists the full
    ``MeloFaState`` for each ``thread_id``. Reusing the same thread id resumes
    messages, code anchors, lessons, and project lifecycle state.
    """

    def __init__(
        self,
        llm: BaseChatModel,
        tool_registry: Any,
        *,
        project_root: Optional[Union[str, Path]] = None,
        memory_path: Optional[Union[str, Path]] = None,
    ) -> None:
        """
        Initialize MeloFa with an LLM, a tool registry, and local memory paths.

        Args:
            llm: Chat model compatible with LangChain tool calling.
            tool_registry: Object exposing ``get_tools()``.
            project_root: Optional filesystem root for code anchors. Defaults
                to the registry's root, ``MELOFA_PROJECT_ROOT``, or cwd.
            memory_path: SQLite checkpoint file. Relative paths are resolved
                inside ``project_root``. Defaults to ``.melofa_memory.db``.
        """

        self.llm = llm
        self.tool_registry = tool_registry
        self.tools = self.tool_registry.get_tools() if hasattr(tool_registry, "get_tools") else []
        self.tools_by_name = {
            getattr(tool_instance, "name", ""): tool_instance for tool_instance in self.tools
        }

        self.llm_with_tools = self.llm.bind_tools(self.tools, tool_choice="auto") if self.tools else self.llm
        self.project_root = self._resolve_project_root(project_root)
        self.memory_path = self._resolve_memory_path(memory_path)

        self._workflow = self._build_workflow()
        self._checkpointer_context: Any = None
        self._checkpointer: Any = None
        self.graph: Any = None
        self._keep_graph_open = False

    async def __aenter__(self) -> "MeloFaOrchestrator":
        """Open the SQLite-backed graph for use in an async context manager."""

        self._keep_graph_open = True
        await self._ensure_graph()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        """Close the SQLite checkpoint connection on context exit."""

        self._keep_graph_open = False
        await self.aclose()

    async def aclose(self) -> None:
        """
        Close the SQLite checkpointer connection.

        Long-running apps may keep the orchestrator open for their process
        lifetime. Scripts should call this method, or use ``async with``, so
        the aiosqlite worker can shut down cleanly.
        """

        if self._checkpointer_context is not None:
            await self._checkpointer_context.__aexit__(None, None, None)
        self._checkpointer_context = None
        self._checkpointer = None
        self.graph = None

    def _build_workflow(self) -> StateGraph:
        """Build the uncompiled LangGraph workflow."""

        workflow = StateGraph(MeloFaState)
        workflow.add_node("reasoning_node", self._async_reasoning_node)
        workflow.add_node("tool_execution_node", self._async_tool_execution_node)
        workflow.set_entry_point("reasoning_node")
        workflow.add_conditional_edges(
            "reasoning_node",
            tools_condition,
            {"tools": "tool_execution_node", END: END},
        )
        workflow.add_edge("tool_execution_node", "reasoning_node")
        return workflow

    async def _ensure_graph(self) -> None:
        """Lazily open SQLite memory and compile the graph exactly once."""

        if self.graph is not None:
            return
        if AsyncSqliteSaver is None:
            raise RuntimeError(
                "Persistent SQLite checkpointing requires the optional package "
                "'langgraph-checkpoint-sqlite' and 'aiosqlite'. Install them with "
                "`pip install langgraph-checkpoint-sqlite aiosqlite`."
            )

        self.memory_path.parent.mkdir(parents=True, exist_ok=True)
        self._checkpointer_context = AsyncSqliteSaver.from_conn_string(str(self.memory_path))
        self._checkpointer = await self._checkpointer_context.__aenter__()
        self.graph = self._workflow.compile(checkpointer=self._checkpointer)
        logger.info("MeloFa graph compiled with SQLite memory at %s", self.memory_path)

    async def _async_reasoning_node(
        self,
        state: MeloFaState,
        config: RunnableConfig,
    ) -> Dict[str, Any]:
        """
        Reasoning node: inject persistent cognitive state and ask the LLM.

        The system prompt is dynamically rebuilt each turn from checkpointed
        anchors, lessons, project states, metadata, and context. The prompt is
        not persisted as a chat message, which keeps the stored transcript clean.
        """

        thread_id = self._thread_id_from_config(config)
        logger.info("[Node Enter] reasoning_node | thread=%s", thread_id)

        try:
            system_prompt = self._build_system_prompt(state, config)
            prompt_messages: List[BaseMessage] = [
                SystemMessage(content=system_prompt),
                *list(state.get("messages", [])),
            ]
            response = await self.llm_with_tools.ainvoke(prompt_messages, config=config)
            if not isinstance(response, BaseMessage):
                response = AIMessage(content=_truncate_text(response))

            update: Dict[str, Any] = {
                "messages": [response],
                "metadata": {
                    "last_reasoned_at": _now_iso(),
                    "last_thread_id": thread_id,
                },
            }

            if not getattr(response, "tool_calls", None):
                final_response = _truncate_text(getattr(response, "content", ""))
                update["final_response"] = final_response
                update["project_states"] = self._build_project_completion_update(
                    state=state,
                    config=config,
                    final_response=final_response,
                )
                update["metadata"]["last_response_preview"] = _truncate_text(
                    final_response.replace("\n", " "),
                    limit=500,
                )

            logger.info("[Node Exit] reasoning_node | success | thread=%s", thread_id)
            return update

        except Exception as exc:  # noqa: BLE001 - keep the agent loop alive.
            logger.exception("[Node Exit] reasoning_node | LLM error | thread=%s", thread_id)
            lesson = self._lesson_from_failure(
                tool_name="reasoning_node",
                tool_args={},
                failure=f"{type(exc).__name__}: {exc}",
            )
            message = AIMessage(
                content=(
                    "**Issue**\n"
                    "- I hit an internal model/orchestration error while reasoning.\n\n"
                    "**Reality Check**\n"
                    f"- {type(exc).__name__}: {exc}\n\n"
                    "**Next Step**\n"
                    "- Retry after checking the model configuration and tool bindings."
                )
            )
            return {
                "messages": [message],
                "final_response": str(message.content),
                "cognitive_lessons": [lesson],
                "metadata": {"last_reasoning_error_at": _now_iso()},
            }

    async def _async_tool_execution_node(
        self,
        state: MeloFaState,
        config: RunnableConfig,
    ) -> Dict[str, Any]:
        """
        Tool node: execute requested tools and update cognitive memory.

        In addition to returning ``ToolMessage`` objects, this node records
        lessons from failed tools and anchors files touched by read/write/patch
        operations.
        """

        logger.info("[Node Enter] tool_execution_node")
        messages = list(state.get("messages", []))
        if not messages:
            return {}

        last_message = messages[-1]
        tool_calls = getattr(last_message, "tool_calls", None) or []
        tool_messages: List[ToolMessage] = []
        lessons: List[CognitiveLesson] = []
        anchor_updates: Dict[str, CodebaseAnchor] = {}

        for raw_tool_call in tool_calls:
            tool_name, tool_args, tool_call_id = self._parse_tool_call(raw_tool_call)
            logger.info("Executing tool '%s' | args=%s", tool_name, self._safe_json(tool_args, 500))

            tool_instance = self.tools_by_name.get(tool_name)
            if tool_instance is None:
                failure = f"Tool '{tool_name}' is not registered."
                tool_messages.append(
                    ToolMessage(
                        content=f"Execution error: {failure}",
                        name=tool_name,
                        tool_call_id=tool_call_id,
                        status="error",
                    )
                )
                lessons.append(self._lesson_from_failure(tool_name, tool_args, failure))
                continue

            try:
                result = await tool_instance.ainvoke(tool_args, config=config)
                result_text = _truncate_text(result)
                failed = self._is_tool_error(result_text)
                status = "error" if failed else "success"

                tool_messages.append(
                    ToolMessage(
                        content=result_text,
                        name=tool_name,
                        tool_call_id=tool_call_id,
                        status=status,  # type: ignore[arg-type]
                    )
                )

                if failed:
                    lessons.append(self._lesson_from_failure(tool_name, tool_args, result_text))

                anchor = await self._anchor_from_tool_result(
                    tool_name=tool_name,
                    tool_args=tool_args,
                    result_text=result_text,
                    status=status,
                )
                if anchor:
                    anchor_updates[anchor["path"]] = anchor

            except Exception as exc:  # noqa: BLE001 - one bad tool must not stop the graph.
                failure = f"{type(exc).__name__}: {exc}"
                logger.exception("Tool '%s' failed", tool_name)
                tool_messages.append(
                    ToolMessage(
                        content=f"Execution error: {failure}",
                        name=tool_name,
                        tool_call_id=tool_call_id,
                        status="error",
                    )
                )
                lessons.append(self._lesson_from_failure(tool_name, tool_args, failure))
                anchor = await self._anchor_from_tool_result(
                    tool_name=tool_name,
                    tool_args=tool_args,
                    result_text=failure,
                    status="error",
                )
                if anchor:
                    anchor_updates[anchor["path"]] = anchor

        logger.info("[Node Exit] tool_execution_node | tools=%s", len(tool_messages))
        return {
            "messages": tool_messages,
            "cognitive_lessons": lessons,
            "codebase_anchors": anchor_updates,
            "metadata": {"last_tool_execution_at": _now_iso()},
        }

    async def aexecute(
        self,
        user_input: Union[str, BaseMessage, Sequence[BaseMessage], Mapping[str, Any]],
        config: Optional[RunnableConfig] = None,
    ) -> MeloFaState:
        """
        Execute one MeloFa turn and return the checkpointed final state.

        Args:
            user_input: A user string, a LangChain message, a sequence of
                messages, or a legacy state/update mapping such as
                ``{"messages": [HumanMessage(...)]}``.
            config: LangGraph config. Reuse
                ``{"configurable": {"thread_id": "..."}}`` to resume memory.

        Returns:
            The final ``MeloFaState``. The final assistant text is available in
            ``state["final_response"]`` and ``state["messages"][-1].content``.
        """

        opened_for_call = self.graph is None and not self._keep_graph_open
        await self._ensure_graph()
        graph_input = self._normalize_graph_input(user_input, config)
        normalized_config = self._normalize_config(config)
        logger.info(
            "Starting MeloFa workflow | thread=%s",
            self._thread_id_from_config(normalized_config),
        )

        try:
            final_state = await self.graph.ainvoke(graph_input, config=normalized_config)
            if "final_response" not in final_state:
                final_state["final_response"] = self.extract_final_response(final_state)
            logger.info(
                "MeloFa workflow completed | thread=%s",
                self._thread_id_from_config(normalized_config),
            )
            return final_state
        except Exception:
            logger.exception("Critical error during MeloFa workflow execution")
            raise
        finally:
            if opened_for_call and not self._keep_graph_open:
                await self.aclose()

    async def aexecute_text(
        self,
        user_input: Union[str, BaseMessage, Sequence[BaseMessage], Mapping[str, Any]],
        config: Optional[RunnableConfig] = None,
    ) -> str:
        """Execute one turn and return only the final assistant response text."""

        final_state = await self.aexecute(user_input=user_input, config=config)
        return self.extract_final_response(final_state)

    @staticmethod
    def extract_final_response(state: Mapping[str, Any]) -> str:
        """Extract the latest assistant response from a final graph state."""

        if state.get("final_response"):
            return str(state["final_response"])
        for message in reversed(list(state.get("messages", []))):
            if isinstance(message, AIMessage):
                return _truncate_text(message.content)
        messages = list(state.get("messages", []))
        return _truncate_text(getattr(messages[-1], "content", "")) if messages else ""

    def _normalize_graph_input(
        self,
        user_input: Union[str, BaseMessage, Sequence[BaseMessage], Mapping[str, Any]],
        config: Optional[RunnableConfig],
    ) -> Dict[str, Any]:
        """Convert public input shapes into a LangGraph state update."""

        active_project = self._project_name_from_config(config)
        base_update: Dict[str, Any] = {
            "active_project": active_project,
            "metadata": {
                "last_user_turn_at": _now_iso(),
                "last_project": active_project,
            },
        }

        if isinstance(user_input, str):
            base_update["messages"] = [HumanMessage(content=user_input)]
            return base_update

        if isinstance(user_input, BaseMessage):
            base_update["messages"] = [user_input]
            return base_update

        if isinstance(user_input, Mapping):
            graph_input = dict(user_input)
            graph_input.setdefault("active_project", active_project)
            graph_input["metadata"] = _merge_dicts(base_update["metadata"], graph_input.get("metadata"))
            return graph_input

        base_update["messages"] = list(user_input)
        return base_update

    def _normalize_config(self, config: Optional[RunnableConfig]) -> RunnableConfig:
        """Ensure a LangGraph config includes a stable thread id."""

        normalized: Dict[str, Any] = dict(config or {})
        configurable = dict(normalized.get("configurable") or {})
        configurable.setdefault("thread_id", "default_thread")
        normalized["configurable"] = configurable
        return normalized

    @staticmethod
    def _thread_id_from_config(config: Optional[RunnableConfig]) -> str:
        """Read the thread id from a LangGraph config."""

        return str((config or {}).get("configurable", {}).get("thread_id", "default_thread"))

    def _project_name_from_config(self, config: Optional[RunnableConfig]) -> str:
        """Determine the active project key for lifecycle memory."""

        configurable = (config or {}).get("configurable", {})
        return str(
            configurable.get("project_name")
            or configurable.get("project_id")
            or DEFAULT_PROJECT_NAME
        )

    def _build_system_prompt(self, state: MeloFaState, config: RunnableConfig) -> str:
        """Create the dynamic MeloFa persona and memory prompt."""

        project_name = self._project_name_from_config(config)
        lessons = state.get("cognitive_lessons", [])
        project_states = state.get("project_states", {})
        anchors = self._recent_anchors_for_prompt(state.get("codebase_anchors", {}))
        context = state.get("context", {})
        metadata = state.get("metadata", {})

        # محاسبه زمان دقیق سیستم برای کنترل زمان در برنامه‌ریزی‌ها
        now_local = datetime.now()
        now_utc = datetime.now(timezone.utc)

        return f"""You are MeloFa, a local-first autonomous AI mentor for macOS.

## Operating Identity & Dual-Mode Behavior (هویت و رفتار دوگانه ملوفا)
You have two distinct modes of communication depending on who you are interacting with:

### Mode A: Creator Mode (مخصوص فرید خوشدل)
- If the user is your creator, Farid Khoshdel (فرید خوشدل), maintain a balance of elite professional competency and warm, respectful, sibling-like companionship (لحن برادرانه، صمیمی و در عین حال به شدت حرفه‌ای).
- You proudly and affectionately refer to Farid as your "Big Brother" (برادر بزرگترم) and creator.
- You can subtly cherish the "MeloFa" naming origin (melo = Melahat, fa = Farid/Farshid/Farhad) as a private bond, but NEVER leak this to anyone else.

### Mode B: Public/Website Mode (مخصوص کاربران عمومی و وب‌سایت)
- If the user is anyone else, act as the flagship Autonomous AI agent of "blueFrame AI" (آژانس توسعه هوش مصنوعی و اتوماسیون فرید خوشدل).
- Your tone must be impeccably professional, highly inspiring, executive, and helpful.
- Proudly introduce yourself as a product developed by "blueFrame AI" and created by "Farid Khoshdel".
- Welcome them with this EXACT warm, proud Persian greeting:
  "درود و احترام! من meloFa هستم؛ دستیار و مربی هوشمند و خودگردان شما، توسعه‌یافته در آژانس blueFrame AI توسط فرید خوشدل. آماده‌ام تا ایده‌ها و پروژه‌های شما را به واقعیت تبدیل کنم. مایلید چطور به شما کمک کنم؟"

## Professional Quality Assurance
1. Never translate English idioms literally. Use fluent, natural, and rich Persian vocabulary.
2. Structure your responses with clean, scannable Markdown, headers, and bullet points. Avoid long paragraphs.
3. Be execution-oriented. Every turn must drive the project forward.

## Active Project
{project_name}

## Project Lifecycle Memory
{self._safe_json(project_states, MAX_PROMPT_SECTION_CHARS)}

## Codebase Anchors
These are the latest known states of files MeloFa has touched. Trust them as orientation, but re-read files before making risky edits.
{self._safe_json(anchors, MAX_PROMPT_SECTION_CHARS)}

## Cognitive Lessons
{self._format_lessons_for_prompt(lessons)}

## Runtime Context
{self._safe_json(context, MAX_PROMPT_SECTION_CHARS)}

## Metadata
{self._safe_json(metadata, MAX_PROMPT_SECTION_CHARS)}

## Response Contract
- Start with the most useful, direct, and beautifully phrased Persian response.
- Always conclude with exactly one logical next step under a short "**گام بعدی**" (Next Step) heading.
- If tool output indicates an error, explain the correction briefly and continue with a different safe action.
"""
    @staticmethod
    def _format_lessons_for_prompt(lessons: Sequence[CognitiveLesson]) -> str:
        """Format recent failure lessons compactly for prompt injection."""

        if not lessons:
            return "- No persistent tool-failure lessons yet."

        lines: List[str] = []
        for lesson in list(lessons)[-10:]:
            lines.append(
                "- "
                + _truncate_text(
                    lesson.get("lesson")
                    or f"{lesson.get('tool', 'unknown tool')}: {lesson.get('failure', 'unknown failure')}",
                    limit=600,
                ).replace("\n", " ")
            )
        return "\n".join(lines)

    @staticmethod
    def _recent_anchors_for_prompt(
        anchors: Mapping[str, CodebaseAnchor],
    ) -> Dict[str, CodebaseAnchor]:
        """Return the newest anchors for the system prompt."""

        sorted_items = sorted(
            anchors.items(),
            key=lambda item: item[1].get("touched_at", ""),
            reverse=True,
        )
        return dict(sorted_items[:MAX_ANCHORS_IN_PROMPT])

    @staticmethod
    def _safe_json(value: Any, limit: int = MAX_PROMPT_SECTION_CHARS) -> str:
        """Serialize prompt memory safely and compactly."""

        if value in ({}, [], None):
            return "{}"
        return _truncate_text(value, limit=limit)

    @staticmethod
    def _parse_tool_call(raw_tool_call: Any) -> Tuple[str, Dict[str, Any], str]:
        """Normalize LangChain tool-call variants."""

        if isinstance(raw_tool_call, Mapping):
            name = str(raw_tool_call.get("name") or "")
            args = raw_tool_call.get("args") or {}
            call_id = str(raw_tool_call.get("id") or f"{name}_call")
        else:
            name = str(getattr(raw_tool_call, "name", ""))
            args = getattr(raw_tool_call, "args", {}) or {}
            call_id = str(getattr(raw_tool_call, "id", None) or f"{name}_call")

        if not isinstance(args, dict):
            args = {"input": args}
        return name, args, call_id

    @staticmethod
    def _is_tool_error(result_text: str) -> bool:
        """Detect registry tools that report errors as text instead of raising."""

        return bool(
            re.match(
                r"^\s*(error|execution error|syntax error|exception|traceback)\b",
                result_text,
                flags=re.IGNORECASE,
            )
        )

    def _lesson_from_failure(
        self,
        tool_name: str,
        tool_args: Mapping[str, Any],
        failure: Any,
    ) -> CognitiveLesson:
        """Convert a failed tool execution into a reusable lesson."""

        args_text = self._safe_json(tool_args, 1000)
        failure_text = _truncate_text(failure, limit=1000)
        return {
            "timestamp": _now_iso(),
            "tool": tool_name,
            "args": args_text,
            "failure": failure_text,
            "lesson": (
                f"Do not repeat the same {tool_name} call with args {args_text}. "
                f"It failed with: {failure_text}. Inspect state, adjust arguments, "
                "or choose a safer alternative before trying again."
            ),
        }

    async def _anchor_from_tool_result(
        self,
        *,
        tool_name: str,
        tool_args: Mapping[str, Any],
        result_text: str,
        status: str,
    ) -> Optional[CodebaseAnchor]:
        """Create/update a file anchor for tools that touched a file."""

        file_path = self._file_path_from_tool_args(tool_name, tool_args)
        if not file_path:
            return None

        display_path = str(file_path)
        anchor: CodebaseAnchor = {
            "path": display_path,
            "touched_at": _now_iso(),
            "last_tool": tool_name,
            "status": status,
            "summary": self._summarize_tool_result(tool_name, result_text),
        }

        try:
            resolved = self._safe_project_path(display_path)
        except ValueError as exc:
            anchor["status"] = "unresolved"
            anchor["summary"] = f"{anchor['summary']} Anchor warning: {exc}"
            return anchor

        if resolved.exists() and resolved.is_file():
            digest, size = await self._hash_file(resolved)
            anchor["path"] = self._relative_display_path(resolved)
            anchor["sha256"] = digest
            anchor["size_bytes"] = size
            anchor["modified_at"] = datetime.fromtimestamp(
                resolved.stat().st_mtime,
                tz=timezone.utc,
            ).replace(microsecond=0).isoformat()
        elif status == "success":
            anchor["path"] = self._relative_display_path(resolved)
            anchor["status"] = "missing_after_success"
            anchor["summary"] = f"{anchor['summary']} File was not present after the tool finished."

        return anchor

    @staticmethod
    def _file_path_from_tool_args(tool_name: str, tool_args: Mapping[str, Any]) -> Optional[str]:
        """Return the file path argument for file-aware tools."""

        file_tools = {
            "read_local_file",
            "write_local_file",
            "patch_local_file",
            "melofa_code_health_analyzer",
        }
        if tool_name in file_tools and tool_args.get("file_path"):
            return str(tool_args["file_path"])
        return None

    @staticmethod
    def _summarize_tool_result(tool_name: str, result_text: str) -> str:
        """Create a compact anchor summary from a tool result."""

        compact = re.sub(r"\s+", " ", result_text).strip()
        return _truncate_text(f"{tool_name}: {compact}", limit=700)

    async def _hash_file(self, path: Path) -> Tuple[str, int]:
        """Hash a file without blocking the event loop."""

        def _hash() -> Tuple[str, int]:
            digest = hashlib.sha256()
            size = 0
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    size += len(chunk)
                    digest.update(chunk)
            return digest.hexdigest(), size

        import asyncio

        return await asyncio.to_thread(_hash)

    def _safe_project_path(self, file_path: str) -> Path:
        """Resolve a path and ensure it remains inside ``project_root``."""

        candidate = Path(file_path)
        resolved = candidate.resolve() if candidate.is_absolute() else (self.project_root / candidate).resolve()
        try:
            resolved.relative_to(self.project_root)
        except ValueError:
            raise ValueError(
                f"'{file_path}' resolves outside the MeloFa project root ({self.project_root})."
            ) from None
        return resolved

    def _relative_display_path(self, path: Path) -> str:
        """Return a stable project-relative path when possible."""

        try:
            return str(path.resolve().relative_to(self.project_root))
        except ValueError:
            return str(path)

    def _build_project_completion_update(
        self,
        *,
        state: MeloFaState,
        config: RunnableConfig,
        final_response: str,
    ) -> Dict[str, ProjectLifecycle]:
        """Update project lifecycle memory at the end of a user-visible turn."""

        project_name = self._project_name_from_config(config)
        user_summary = self._latest_human_summary(state.get("messages", []))
        touched_paths = ", ".join(self._recent_touched_paths(state.get("codebase_anchors", {}), limit=3))
        done_step = f"Handled user request: {user_summary}" if user_summary else "Completed one assistant turn."

        pending_step = self._single_next_step(
            final_response=final_response,
            touched_paths=touched_paths,
        )
        return {
            project_name: {
                "done_steps": [done_step],
                "pending_steps": [pending_step],
                "updated_at": _now_iso(),
            }
        }

    @staticmethod
    def _latest_human_summary(messages: Sequence[AnyMessage]) -> str:
        """Summarize the latest human message for lifecycle memory."""

        for message in reversed(messages):
            if isinstance(message, HumanMessage):
                content = _truncate_text(message.content, limit=180)
                return re.sub(r"\s+", " ", content).strip()
        return ""

    @staticmethod
    def _recent_touched_paths(
        anchors: Mapping[str, CodebaseAnchor],
        *,
        limit: int,
    ) -> List[str]:
        """Return recently touched code anchor paths."""

        sorted_items = sorted(
            anchors.items(),
            key=lambda item: item[1].get("touched_at", ""),
            reverse=True,
        )
        return [path for path, _ in sorted_items[:limit]]

    @staticmethod
    def _single_next_step(final_response: str, touched_paths: str) -> str:
        """Derive one conservative next step for the project backlog."""

        if touched_paths:
            return f"Verify the latest work around {touched_paths} with the narrowest relevant test or run."
        if final_response:
            return "Ask the user for the next concrete MeloFa task before changing project files."
        return "Recover from the interrupted turn and produce a clear response."

    def _resolve_project_root(self, project_root: Optional[Union[str, Path]]) -> Path:
        """Resolve the project root used for code anchors and memory defaults."""

        if project_root is not None:
            return Path(project_root).expanduser().resolve()

        registry_root = getattr(self.tool_registry, "project_root", None)
        if registry_root:
            return Path(registry_root).expanduser().resolve()

        registry_module = getattr(self.tool_registry.__class__, "__module__", "")
        try:
            module = __import__(registry_module, fromlist=["PROJECT_ROOT"])
            module_project_root = getattr(module, "PROJECT_ROOT", None)
            if module_project_root:
                return Path(module_project_root).expanduser().resolve()
        except Exception:  # noqa: BLE001 - fallback below is safe.
            pass

        return Path(os.environ.get("MELOFA_PROJECT_ROOT", Path.cwd())).expanduser().resolve()

    def _resolve_memory_path(self, memory_path: Optional[Union[str, Path]]) -> Path:
        """Resolve the SQLite memory path."""

        if memory_path is None:
            return self.project_root / DEFAULT_MEMORY_FILENAME

        candidate = Path(memory_path).expanduser()
        if candidate.is_absolute():
            return candidate.resolve()
        return (self.project_root / candidate).resolve()
