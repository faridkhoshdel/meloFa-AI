import { useCallback, useRef, useState } from "react";
import { sendMessage, ApiError } from "../lib/api";

let idCounter = 0;
const nextId = () => `m_${Date.now()}_${idCounter++}`;

export function useChat() {
  const [messages, setMessages] = useState([
    {
      id: nextId(),
      role: "assistant",
      content: "سلام 👋 من **ملوفا** هستم. چطور می‌تونم کمکتون کنم؟",
      createdAt: Date.now(),
    },
  ]);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState(null);
  const abortRef = useRef(null);

  // تولید یک شناسه نشست یکتا برای فعال‌سازی حافظه دیتابیس در بک‌اند
  const sessionThreadId = useRef(`web_session_${Date.now()}`);

  const send = useCallback(
    async (text) => {
      const trimmed = text.trim();
      if (!trimmed || isSending) return;

      setError(null);

      const userMsg = {
        id: nextId(),
        role: "user",
        content: trimmed,
        createdAt: Date.now(),
      };

      setMessages((prev) => [...prev, userMsg]);
      setIsSending(true);

      const controller = new AbortController();
      abortRef.current = controller;

      try {
        // ارسال پیام به همراه thread_id و بدون تاریخچه‌ی اضافی
        const data = await sendMessage(trimmed, sessionThreadId.current, controller.signal);
        
        // استخراج متن دقیقاً از کلیدی که FastAPI برمی‌گرداند
        const replyText = data?.response ?? "";

        setMessages((prev) => [
          ...prev,
          {
            id: nextId(),
            role: "assistant",
            content: replyText || "پاسخی از سرور دریافت نشد.",
            createdAt: Date.now(),
          },
        ]);
      } catch (err) {
        if (err.name === "AbortError") return;
        const msg = err instanceof ApiError ? err.message : "خطای غیرمنتظره‌ای رخ داد.";
        setError(msg);
        setMessages((prev) => [
          ...prev,
          {
            id: nextId(),
            role: "assistant",
            content: `⚠️ ${msg}`,
            createdAt: Date.now(),
            isError: true,
          },
        ]);
      } finally {
        setIsSending(false);
        abortRef.current = null;
      }
    },
    [messages, isSending]
  );

  const cancel = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  return { messages, isSending, error, send, cancel };
}