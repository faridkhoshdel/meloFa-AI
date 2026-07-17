import { useEffect, useRef, useState } from "react";

export default function MessageInput({ onSend, isSending, onCancel }) {
  const [value, setValue] = useState("");
  const textareaRef = useRef(null);

  // بلندشدن خودکار textarea تا چند خط، بدون به‌هم‌ریختن لی‌اوت
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "0px";
    el.style.height = Math.min(el.scrollHeight, 160) + "px";
  }, [value]);

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!value.trim() || isSending) return;
    onSend(value);
    setValue("");
  };

  const handleKeyDown = (e) => {
    // Enter برای ارسال، Shift+Enter برای خط جدید
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit(e);
    }
  };

  return (
    <form
      onSubmit={handleSubmit}
      className="flex items-end gap-2 border-t border-base-border bg-base-bg/95 backdrop-blur px-3 py-3 sm:px-5"
    >
      <textarea
        ref={textareaRef}
        rows={1}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="پیامت رو بنویس..."
        dir="rtl"
        className="melofa-scroll flex-1 resize-none rounded-2xl bg-base-surface border border-base-border px-4 py-3 text-[0.95rem] text-base-text placeholder:text-base-muted outline-none transition-colors focus:border-accent/60"
      />

      {isSending ? (
        <button
          type="button"
          onClick={onCancel}
          className="shrink-0 rounded-full border border-base-border bg-base-surface px-4 py-3 text-sm text-base-muted transition-colors hover:text-base-text"
        >
          لغو
        </button>
      ) : (
        <button
          type="submit"
          disabled={!value.trim()}
          className="shrink-0 rounded-full bg-accent px-4 py-3 text-white transition-colors hover:bg-accent-hover disabled:opacity-40 disabled:hover:bg-accent"
          aria-label="ارسال پیام"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" className="rotate-180">
            <path
              d="M4 12L20 4L14 20L11 13L4 12Z"
              fill="currentColor"
              strokeLinejoin="round"
            />
          </svg>
        </button>
      )}
    </form>
  );
}
