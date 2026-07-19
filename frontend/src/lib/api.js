// src/lib/api.js
const API_BASE_URL = import.meta.env?.VITE_API_BASE_URL || "http://127.0.0.1:8000";

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/**
 * ارسال پیام به /chat و دریافت پاسخ ملوفا.
 * @param {string} message - متن پیام کاربر
 * @param {string} threadId - شناسه نشست برای حافظه بک‌اند
 * @param {AbortSignal} [signal] - برای امکان لغو درخواست
 */
export async function sendMessage(message, threadId = "web_user_default", signal) {
  let response;
  try {
    response = await fetch(`${API_BASE_URL}/chat`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        // دور زدن صفحه هشدار ngrok برای اتصالات موبایل و کاربران خارجی
        'ngrok-skip-browser-warning': 'true'
      },
      body: JSON.stringify({
        message: message, 
        thread_id: threadId,
        project_name: "MeloFa"
      }),
      signal,
    });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    throw new ApiError("اتصال به سرور ملوفا برقرار نشد. مطمئن شوید بک‌اند در حال اجراست.", 0);
  }

  if (!response.ok) {
    let detail = "";
    try {
      const data = await response.json();
      detail = data?.detail || data?.message || "";
    } catch {
      /* بدنه‌ی خطا JSON نبود، مشکلی نیست */
    }
    throw new ApiError(detail || `خطای سرور (${response.status})`, response.status);
  }

  return response.json(); 
}