import { useState } from "react";
import { useChat } from "../hooks/useChat";
import MessageBubble from "./MessageBubble";
import MessageInput from "./MessageInput";

// نشان خطی ملوفا — چند خط عمودی به‌شکل موج صدا
// هنگام سکون به‌آرامی نفس می‌کشد، هنگام پردازش پیام موج می‌زند
function WaveMark({ active }) {
  const bars = [6, 11, 16, 10, 5];
  return (
    <div className="flex items-end gap-[3px] h-4">
      {bars.map((h, i) => (
        <span
          key={i}
          className="w-[2px] rounded-full bg-[#D9BB79]"
          style={{
            height: `${h}px`,
            animation: `${active ? "melofa-wave" : "melofa-breathe"} ${
              active ? "0.9s" : "3.2s"
            } ease-in-out infinite`,
            animationDelay: `${i * 0.12}s`,
            opacity: active ? 1 : 0.55,
          }}
        />
      ))}
    </div>
  );
}

export default function ChatWindow() {
  const { messages, isSending, send } = useChat();
  const [lang, setLang] = useState("EN"); // وضعیت زبان

  const toggleLang = () => setLang((prev) => (prev === "EN" ? "FA" : "EN"));
  const isFa = lang === "FA";

  return (
    <div
      dir={isFa ? "rtl" : "ltr"}
      className="relative flex flex-col h-full bg-[#070A13] border border-[#D9BB79]/10 shadow-[0_30px_80px_-20px_rgba(0,0,0,0.85)] rounded-2xl overflow-hidden"
      style={{ fontFamily: isFa ? "'Vazirmatn','IRANYekanX','YekanBakhFaNum',sans-serif" : "'Raleway','Inter',sans-serif" }}
    >
      <style>{`
        @import url('https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@400;500;600&family=Raleway:wght@300;400;500;600&display=swap');

        @keyframes melofa-breathe {
          0%, 100% { transform: scaleY(0.55); opacity: 0.4; }
          50% { transform: scaleY(1); opacity: 0.85; }
        }
        @keyframes melofa-wave {
          0%, 100% { transform: scaleY(0.4); }
          50% { transform: scaleY(1.15); }
        }
        .melofa-scroll::-webkit-scrollbar { width: 6px; }
        .melofa-scroll::-webkit-scrollbar-track { background: transparent; }
        .melofa-scroll::-webkit-scrollbar-thumb {
          background: rgba(217,187,121,0.18);
          border-radius: 999px;
        }
        .melofa-scroll::-webkit-scrollbar-thumb:hover {
          background: rgba(217,187,121,0.32);
        }
        .melofa-wordmark {
          font-family: 'Cormorant Garamond', serif;
          letter-spacing: 0.02em;
        }
      `}</style>

      {/* درخشش ملایم پس‌زمینه، سرمه‌ای عمیق با هاله طلایی محو در بالای صفحه */}
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.35]"
        style={{
          background:
            "radial-gradient(600px 240px at 15% -10%, rgba(217,187,121,0.10), transparent 60%), radial-gradient(500px 200px at 100% 0%, rgba(217,187,121,0.05), transparent 65%)",
        }}
      />

      {/* هدر */}
      <header className="relative z-10 px-5 py-4 flex justify-between items-center bg-[#0A0E1A]/80 backdrop-blur-xl border-b border-[#D9BB79]/10">
        <div className="flex items-center gap-3">
          <WaveMark active={isSending} />
          <div className="flex items-baseline gap-1.5">
            <h1 className="melofa-wordmark text-[22px] leading-none font-medium text-[#F2EFE6]">
              Melo<span className="text-[#D9BB79]">Fa</span>
            </h1>
            <span className="text-[10px] uppercase tracking-[0.25em] text-[#8991A8] translate-y-[1px]">
              Core
            </span>
          </div>
        </div>

        <button
          onClick={toggleLang}
          className="relative px-3.5 py-1.5 text-[11px] font-medium tracking-wide rounded-full text-[#D9BB79] border border-[#D9BB79]/25 hover:border-[#D9BB79]/60 hover:bg-[#D9BB79]/[0.06] transition-all duration-300"
        >
          {lang}
        </button>
      </header>

      {/* ناحیه چت */}
      <div className="melofa-scroll relative z-10 flex-1 overflow-y-auto p-6 space-y-6 scroll-smooth">
        {messages.map((msg) => (
          <MessageBubble key={msg.id} message={msg} />
        ))}
        {isSending && (
          <div className="flex items-center gap-2.5 text-[#8991A8] text-sm px-4">
            <WaveMark active />
            <span className="tracking-wide">
              {isFa ? "ملوفا در حال پردازش..." : "MeloFa is thinking..."}
            </span>
          </div>
        )}
      </div>

      {/* ورودی پیام */}
      <div className="relative z-10 p-4 bg-[#0A0E1A]/80 backdrop-blur-xl border-t border-[#D9BB79]/10">
        <div className="rounded-xl border border-[#D9BB79]/15 focus-within:border-[#D9BB79]/50 transition-colors duration-300 bg-[#0D1220]">
          <MessageInput onSend={send} disabled={isSending} />
        </div>
      </div>
    </div>
  );
}