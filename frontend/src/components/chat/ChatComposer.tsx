"use client";

import { forwardRef, useEffect, useState, type FormEvent, type KeyboardEvent } from "react";
import { SendHorizontal } from "lucide-react";
import { cn } from "@/lib/cn";
import { useChatText } from "./chat-language";
import { MAX_MESSAGE_LENGTH } from "./useChat";

interface Props {
  disabled: boolean;
  /** Returns false when the text was not accepted; it then stays in the input. */
  onSend: (text: string) => boolean;
  /** Shown while the last message was refused as personal data. `draft` is text to give back for editing. */
  blocked: { draft?: string } | null;
  onEdit: () => void;
}

export const ChatComposer = forwardRef<HTMLTextAreaElement, Props>(function ChatComposer({ disabled, onSend, blocked, onEdit }, ref) {
  const t = useChatText();
  const [value, setValue] = useState("");
  useEffect(() => {
    if (blocked?.draft) setValue((current) => current || blocked.draft || "");
  }, [blocked]);
  const remaining = MAX_MESSAGE_LENGTH - value.length;
  const canSend = value.trim().length > 0 && !disabled;

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    if (!canSend) return;
    if (onSend(value)) setValue("");
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  return (
    <form onSubmit={submit} className="border-t border-line bg-surface p-3">
      {blocked ? (
        <p id="chat-privacy" role="alert" className="mb-2 rounded border border-warning/30 bg-warning-soft px-3 py-2 text-[0.8rem] leading-snug text-ink">
          {t.personalData}
        </p>
      ) : null}
      <div className="flex items-end gap-2 rounded-xl border border-line bg-page px-3 py-2 focus-within:border-brand">
        <label htmlFor="chat-input" className="sr-only">
          {t.input}
        </label>
        <textarea
          id="chat-input"
          ref={ref}
          rows={1}
          value={value}
          maxLength={MAX_MESSAGE_LENGTH}
          onChange={(e) => {
            setValue(e.target.value);
            if (blocked) onEdit();
          }}
          onKeyDown={onKeyDown}
          placeholder={t.placeholder}
          aria-invalid={blocked ? true : undefined}
          aria-describedby={blocked ? "chat-privacy chat-input-hint" : "chat-input-hint"}
          className="max-h-32 min-h-[1.5rem] flex-1 resize-none bg-transparent text-[0.92rem] leading-6 text-ink placeholder:text-ink-soft focus:outline-none [field-sizing:content]"
        />
        <button
          type="submit"
          disabled={!canSend}
          aria-label={t.send}
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-brand text-white transition-colors hover:bg-brand-strong disabled:bg-line disabled:text-ink-soft [html[data-contrast=high]_&]:text-black"
        >
          <SendHorizontal aria-hidden="true" className="h-4 w-4" />
        </button>
      </div>
      <div id="chat-input-hint" className="mt-1.5 flex justify-between px-1 text-[0.68rem] text-ink-soft">
        <span>{t.hint}</span>
        <span className={cn(remaining < 100 ? "text-warning" : "")} aria-live="polite">
          {remaining < 200 ? `${remaining} ${t.remaining}` : ""}
        </span>
      </div>
    </form>
  );
});
