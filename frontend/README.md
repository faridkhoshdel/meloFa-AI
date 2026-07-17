# MeloFa Chat UI

رابط کاربری چت مینیمالیست و تیره برای MeloFa، ساخته‌شده با React + Tailwind، آماده برای ادغام در پروژه‌ی فعلی و خروجی‌گیری بعدی با Tauri.

## نصب وابستگی‌ها

```bash
npm install react-markdown remark-gfm
```

(فرض بر این است که React + Vite + Tailwind از قبل در پروژه راه‌اندازی شده — دقیقاً مثل ساختار blueframe-ai-website-planner.)

## ساختار فایل‌ها

```
src/
  components/
    ChatWindow.jsx      # کانتینر اصلی: هدر + لیست پیام‌ها + ورودی
    MessageBubble.jsx    # حباب پیام + رندر Markdown
    MessageInput.jsx     # textarea خودکار-بلندشونده + دکمه ارسال
    TypingIndicator.jsx  # انیمیشن سه‌نقطه هنگام انتظار پاسخ
  hooks/
    useChat.js            # منطق state، ارسال پیام، خطا، لغو درخواست
  lib/
    api.js                 # فقط لایه‌ی fetch به بک‌اند
  index.css                # فونت‌ها، رنگ پایه، استایل Markdown
tailwind.config.js
```

جداسازی UI (`components`) از منطق (`hooks`) و شبکه (`lib`) عمداً انجام شده تا:
1. تست‌پذیر باشد،
2. بعداً بتوانی `sendMessage` را با استریم SSE/WebSocket جایگزین کنی بدون دست‌زدن به UI،
3. برای اپ Native (Tauri) فقط لایه‌ی `api.js` نیاز به تغییر آدرس دارد.

## اتصال به بک‌اند

آدرس API از متغیر محیطی خوانده می‌شود. یک فایل `.env` بساز:

```
VITE_API_BASE_URL=http://127.0.0.1:8000
```

بک‌اند باید روی `POST /chat` بدنه‌ای شبیه زیر بپذیرد:

```json
{ "message": "سلام", "history": [{ "role": "user", "content": "..." }] }
```

و پاسخی شامل `{ "reply": "متن پاسخ ملوفا (markdown)" }` برگرداند.

## فونت‌ها (مهم برای Tauri)

در `src/index.css` فونت‌های Vazirmatn و Inter به‌صورت self-hosted (از `/public/fonts/`) لود می‌شوند، نه از Google Fonts CDN. دلیل: اپ‌های Tauri معمولاً بدون اتصال دائمی اینترنت اجرا می‌شوند، پس فونت باید داخل باندل باشد.

فایل‌های woff2 را در `public/fonts/` قرار بده:
- `Inter-Variable.woff2`
- `Vazirmatn-Regular.woff2` / `Vazirmatn-Medium.woff2` / `Vazirmatn-Bold.woff2`

## نکات مقیاس‌پذیری برای Tauri

- هیچ وابستگی به `window`/`document` خارج از رفتار استاندارد مرورگر استفاده نشده، پس در WebView تائوری هم بدون تغییر کار می‌کند.
- `fetch` به‌جای axios استفاده شده (بدون وابستگی اضافه، سازگار با محدودیت‌های CSP تائوری).
- برای پروداکشن حتماً `tauri.conf.json` → `dangerousRemoteDomainIpcAccess`/CSP را طوری تنظیم کن که فقط دامنه‌ی بک‌اند واقعی مجاز باشد (نه `127.0.0.1:8000` که فقط برای توسعه است).
- انیمیشن‌ها با CSS خالص (Tailwind keyframes) پیاده شده‌اند، نه کتابخانه‌ی جانبی سنگین مثل framer-motion — برای باندل سبک‌تر در اپ Native.

## استفاده

```jsx
import App from "./App";
// در main.jsx معمول Vite همین App رندر می‌شود
```
