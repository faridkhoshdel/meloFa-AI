import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

function formatTime(ts) {
  try {
    return new Date(ts).toLocaleTimeString("fa-IR", {
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

/**
 * حباب پیام. طبق سیستم طراحی:
 * - کاربر: سمت راست، پس‌زمینه‌ی accent
 * - ملوفا: سمت چپ، پس‌زمینه‌ی surface + رندر مارک‌داون
 *
 * توجه: چون کانتینر والد dir="rtl" است، در فلکس‌باکس RTL محور
 * «شروع» سمت راست است؛ پس justify-start = راست و justify-end = چپ.
 */
export default function MessageBubble({ message }) {
  const isUser = message.role === "user";

  return (
    <div
      className={`flex w-full ${isUser ? "justify-start" : "justify-end"} animate-bubble-in`}
    >
      <div
        className={[
          "max-w-[80%] sm:max-w-[65%] px-4 py-3 rounded-bubble text-[0.95rem]",
          isUser
            ? "bg-accent text-white rounded-br-md"
            : message.isError
            ? "bg-red-950/40 border border-red-900/50 text-red-200 rounded-bl-md"
            : "bg-base-surface border border-base-border text-base-text rounded-bl-md",
        ].join(" ")}
      >
        {isUser ? (
          <p className="whitespace-pre-wrap break-words">{message.content}</p>
        ) : (
          <div className="md-content break-words">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {message.content}
            </ReactMarkdown>
          </div>
        )}

        <div
          className={`mt-1.5 text-[0.68rem] ${
            isUser ? "text-white/60" : "text-base-muted"
          }`}
        >
          {formatTime(message.createdAt)}
        </div>
      </div>
    </div>
  );
}
