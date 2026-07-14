import logging
from typing import Annotated, Any, Dict, List, Sequence
from typing_extensions import TypedDict

from langchain_core.messages import AnyMessage, BaseMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages

# تنظیمات لاگ‌گیری ساختاریافته برای قابلیت مشاهده‌پذیری (Observability)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s"
)
logger = logging.getLogger("MeloFa.Orchestrator")


class AgentState(TypedDict):
    """
    وضعیت (State) عامل که در طول گراف جریان دارد.
    کلید messages از تابع add_messages برای ادغام تاریخچه استفاده می‌کند.
    """
    messages: Annotated[Sequence[AnyMessage], add_messages]
    context: Dict[str, Any]
    metadata: Dict[str, Any]


class MeloFaOrchestrator:
    """
    هسته اصلی مدیریت عامل‌ها در پلتفرم MeloFa.
    این کلاس گراف LangGraph را پیکربندی، کامپایل و اجرا می‌کند.
    """

    def __init__(self, llm: BaseChatModel, tool_registry: Any):
        """
        ایجاد ارکستراتور با تزریق وابستگی‌ها (Dependency Injection).
        
        Args:
            llm: نمونه مدل زبانی (مانند ChatOpenAI یا ChatAnthropic)
            tool_registry: رجیستری ابزارها که ابزارهای در دسترس را فراهم می‌کند
        """
        self.llm = llm
        self.tool_registry = tool_registry
        self.tools = self.tool_registry.get_tools() if hasattr(tool_registry, "get_tools") else []
        
        # اتصال ابزارها به مدل زبانی
        if self.tools:
            self.llm_with_tools = self.llm.bind_tools(self.tools)
        else:
            self.llm_with_tools = self.llm

        self.graph = self._build_graph()

    def _build_graph(self):
        """ساخت و کامپایل گراف وضعیت عامل."""
        workflow = StateGraph(AgentState)

        # اضافه کردن نودها
        workflow.add_node("reasoning_node", self._async_reasoning_node)
        workflow.add_node("tool_execution_node", self._async_tool_execution_node)

        # تعیین نقطه شروع
        workflow.set_entry_point("reasoning_node")

        # اضافه کردن یال‌های شرطی (Conditional Edges)
        workflow.add_conditional_edges(
            "reasoning_node",
            self._determine_next_step,
            {
                "continue": "tool_execution_node",
                "end": END
            }
        )

        # بازگشت از ابزار به تفکر مجدد
        workflow.add_edge("tool_execution_node", "reasoning_node")

        return workflow.compile()

    async def _async_reasoning_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        """
        نود تفکر: مدل زبانی وضعیت فعلی را بررسی کرده و تصمیم می‌گیرد.
        """
        logger.info(f"[Node Enter] reasoning_node | Thread: {config.get('configurable', {}).get('thread_id', 'unknown')}")
        
        try:
            # در یک سناریوی واقعی، ما context را نیز در قالب SystemMessage به مدل پاس می‌دهیم
            # اینجا مستقیماً پیام‌ها را به LLM می‌فرستیم
            response = await self.llm_with_tools.ainvoke(state["messages"], config=config)
            logger.info("[Node Exit] reasoning_node | Success")
            return {"messages": [response]}
            
        except Exception as e:
            logger.error(f"[Node Exit] reasoning_node | Error LLM Invocation: {str(e)}", exc_info=True)
            # بازگرداندن پیام خطا به عنوان خروجی برای مدیریت مهندسی شده
            error_message = ToolMessage(
                content=f"Error interacting with the AI model: {str(e)}",
                tool_call_id="system_error",
                name="system",
                status="error"
            )
            return {"messages": [error_message]}

    async def _async_tool_execution_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        """
        نود ابزارها: اجرای ناهمگام (Async) ابزارهایی که توسط LLM فراخوانی شده‌اند.
        """
        logger.info("[Node Enter] tool_execution_node")
        
        last_message = state["messages"][-1]
        tool_outputs = []

        if hasattr(last_message, "tool_calls") and last_message.tool_calls:
            for tool_call in last_message.tool_calls:
                tool_name = tool_call["name"]
                tool_args = tool_call["args"]
                tool_call_id = tool_call["id"]
                
                logger.info(f"Executing tool: {tool_name} with args: {tool_args}")
                
                try:
                    # پیدا کردن ابزار از رجیستری و اجرای ناهمگام آن
                    tool_instance = next((t for t in self.tools if t.name == tool_name), None)
                    
                    if not tool_instance:
                        raise ValueError(f"Tool '{tool_name}' not found in registry.")

                    # اجرای ناهمگام ابزار
                    result = await tool_instance.ainvoke(tool_args, config=config)
                    
                    tool_outputs.append(
                        ToolMessage(
                            content=str(result),
                            name=tool_name,
                            tool_call_id=tool_call_id
                        )
                    )
                    logger.info(f"Tool {tool_name} executed successfully.")
                    
                except Exception as e:
                    logger.error(f"Error executing tool {tool_name}: {str(e)}", exc_info=True)
                    # جلوگیری از توقف کل سیستم در صورت خطای یک ابزار (Production-Ready)
                    tool_outputs.append(
                        ToolMessage(
                            content=f"Execution error: {str(e)}",
                            name=tool_name,
                            tool_call_id=tool_call_id,
                            status="error"
                        )
                    )

        logger.info("[Node Exit] tool_execution_node")
        return {"messages": tool_outputs}

    def _determine_next_step(self, state: AgentState) -> str:
        """
        منطق مسیریابی (Routing): بررسی می‌کند که آیا مدل درخواست فراخوانی ابزاری را داده است یا خیر.
        """
        last_message = state["messages"][-1]
        
        # اگر پیام آخر شامل درخواست ابزار باشد، به نود ابزار می‌رویم
        if getattr(last_message, "tool_calls", None):
            return "continue"
        
        # در غیر این صورت، کار تمام است
        return "end"

    async def aexecute(self, inputs: Dict[str, Any], config: RunnableConfig = None) -> AgentState:
        """
        متد اصلی برای اجرای جریان (Workflow) گراف به صورت ناهمگام.
        """
        logger.info("Starting MeloFa Orchestrator workflow execution.")
        
        default_config = config or {"configurable": {"thread_id": "default_thread"}}
        
        try:
            # ainvoke کل گراف را اجرا کرده و وضعیت نهایی را برمی‌گرداند
            final_state = await self.graph.ainvoke(inputs, config=default_config)
            logger.info("Workflow execution completed successfully.")
            return final_state
        except Exception as e:
            logger.critical(f"Critical error during workflow execution: {str(e)}", exc_info=True)
            raise
