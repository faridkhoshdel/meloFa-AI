import os
import asyncio
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

# ایمپورت کردن ارکستراتور (مغز ملوفا)
from backend.app.core_agent_engine.orchestrator import MeloFaOrchestrator

# ایمپورت کردن رجیستری ابزارها (دست‌وپای ملوفا)
from backend.app.tool_registry.registry import ToolRegistry  

# لود کردن متغیرهای محیطی از فایل .env
load_dotenv()

async def main():
    print("🚀 Waking up MeloFa...")

    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        print("❌ Error: OPENROUTER_API_KEY is not set in the environment!")
        return

    print("🧠 Connecting to the LLM (Gemma 4)...")
    llm = ChatOpenAI(
        api_key=api_key,
        base_url="https://openrouter.ai/api/v1",
        model="google/gemma-4-26b-a4b-it:free",
        temperature=0
    )

    print("🔧 Loading tools...")
    tools = ToolRegistry() 

    # ایجاد یک کانفیگ با thread_id ثابت برای فعال‌سازی حافظه پایدار SQLite
    config = {
        "configurable": {
            "thread_id": "farid_local_session",  # شناسه گفتگو برای حفظ حافظه
            "project_name": "MeloFa Core Development"
        }
    }

    print("⚙️ Initializing Orchestrator...")
    async with MeloFaOrchestrator(llm=llm, tool_registry=tools) as melofa:
        print("✅ MeloFa is fully awake and listening!")
        print("💡 Type 'exit' or 'quit' to end the session.")
        print("-" * 60)
        
        while True:
            try:
                # گرفتن ورودی از کاربر بدون بلاک کردن لوپ اسنک (Async Input)
                user_prompt = await asyncio.to_thread(input, "\n👤 You: ")
                
                # شرط خروج
                if user_prompt.strip().lower() in ["exit", "quit"]:
                    print("\n👋 Goodbye! Closing MeloFa...")
                    break
                
                if not user_prompt.strip():
                    continue
                
                print("🤖 MeloFa is thinking...")
                
                # اجرای گام چت با حافظه فعال
                response = await melofa.aexecute_text(user_prompt, config=config)
                print(f"\n🤖 MeloFa: {response}")
                print("-" * 60)
                
            except KeyboardInterrupt:
                print("\n👋 Session interrupted. Goodbye!")
                break
            except Exception as e:
                print(f"\n❌ Error: {e}")

if __name__ == "__main__":
    asyncio.run(main())