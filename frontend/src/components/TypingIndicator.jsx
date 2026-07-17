export default function TypingIndicator() {
  return (
    <div className="flex items-center gap-1 self-start rounded-bubble rounded-bl-md bg-base-surface border border-base-border px-4 py-3 animate-bubble-in">
      <span className="h-1.5 w-1.5 rounded-full bg-base-muted animate-dot-bounce [animation-delay:0ms]" />
      <span className="h-1.5 w-1.5 rounded-full bg-base-muted animate-dot-bounce [animation-delay:150ms]" />
      <span className="h-1.5 w-1.5 rounded-full bg-base-muted animate-dot-bounce [animation-delay:300ms]" />
    </div>
  );
}
