from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware  # اصلاح: اضافه شد
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import os
from langchain_openai import ChatOpenAI
from backend.app.core_agent_engine.orchestrator import MeloFaOrchestrator
from backend.app.tool_registry.registry import ToolRegistry
from dotenv import load_dotenv

load_dotenv()

app = FastAPI(title="MeloFa API")

# اصلاح: افزودن Middleware برای حل خطای 405 و اتصال به فرانت‌اند
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # اجازه به همه دامنه‌ها برای تست
    allow_methods=["*"],
    allow_headers=["*"],
)

# ایجاد یک نمونه ثابت از ملوفا برای مدیریت چت‌ها
llm = ChatOpenAI(
    api_key=os.environ.get("OPENROUTER_API_KEY"),
    base_url="https://openrouter.ai/api/v1",
    model="google/gemma-4-26b-a4b-it:free",
    temperature=0
)
tools = ToolRegistry()
orchestrator = MeloFaOrchestrator(llm=llm, tool_registry=tools)

class ChatRequest(BaseModel):
    message: str
    thread_id: str = "web_user_default"
    project_name: str = "MeloFa"

@app.on_event("startup")
async def startup_event():
    await orchestrator.__aenter__()

@app.on_event("shutdown")
async def shutdown_event():
    await orchestrator.aclose()

@app.post("/chat")
async def chat(request: ChatRequest):
    try:
        config = {
            "configurable": {
                "thread_id": request.thread_id,
                "project_name": request.project_name
            }
        }
        # استفاده از هسته قدرتمند ملوفا برای پردازش درخواست
        response = await orchestrator.aexecute_text(request.message, config=config)
        return {"response": response}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
    from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

# این بخش باید در انتهای فایل و بعد از تمام route های API باشد
# مسیر build در پروژه Vite معمولاً dist است
app.mount("/", StaticFiles(directory="frontend/dist", html=True), name="static")

@app.get("/{full_path:path}")
async def catch_all(full_path: str):
    return FileResponse("frontend/dist/index.html")