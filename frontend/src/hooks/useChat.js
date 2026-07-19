import { useCallback, useRef, useState, useEffect } from "react";
import { sendMessage, ApiError } from "../lib/api";

let idCounter = 0;
const nextId = () => `m_${Date.now()}_${idCounter++}`;

// تابع کمکی برای دریافت یا ساخت Thread ID یکتا در مرورگر کاربر
function getOrCreateThreadId() {
  let threadId = localStorage.getItem("melofa_thread_id");
  if (!threadId) {
    threadId = `web_session_${Date.now()}_${Math.random().toString(36).substring(2, 9)}`;
    localStorage.setItem("melofa_thread_id", threadId);
  }
  return threadId;
}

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

  // استفاده از شناسه یکتا از localStorage
  const sessionThreadId = useRef(getOrCreateThreadId());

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
        const data = await sendMessage(trimmed, sessionThreadId.current, controller.signal);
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
    [isSending]
  );

  const cancel = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  return { messages, isSending, error, send, cancel };
}