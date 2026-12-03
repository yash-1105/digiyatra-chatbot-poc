"use client";

import { useId, useState } from "react";
import { BookOpen, ChevronDown, ExternalLink, PlayCircle } from "lucide-react";
import type { ChatSource } from "@/lib/api";
import { isCuratedVideoUrl } from "@/lib/chat/curated-video";
import { useChatText } from "./chat-language";
import { cn } from "@/lib/cn";

const PLATFORMS: Record<string, string> = { youtube: "YouTube", x: "X", linkedin: "LinkedIn", instagram: "Instagram", facebook: "Facebook" };

function clock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  return `${m}:${String(seconds % 60).padStart(2, "0")}`;
}

export function SourceList({ sources }: { sources: ChatSource[] }) {
  const t = useChatText();
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const video = sources.find((s) => s.sourceType === "curated_video" && isCuratedVideoUrl(s.url));
  const evidence = sources.filter((s) => s.sourceType !== "curated_video");
  if (!video && evidence.length === 0) return null;

  return (
    <div className="mt-2 border-t border-line-soft pt-2">
      {video ? (
        <div className="mb-2 flex items-start gap-2 rounded-lg bg-brand-soft px-2.5 py-2 text-xs leading-snug">
          <PlayCircle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-brand" />
          <div className="min-w-0 space-y-1">
            <p className="font-semibold text-ink">{video.title}</p>
            <p className="text-ink-soft">{t.videoAttribution}</p>
            <a href={video.url} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-6 items-center gap-1 font-semibold text-brand underline underline-offset-2">
              {t.watchVideo}
              <ExternalLink aria-hidden="true" className="h-3 w-3" />
              <span className="sr-only"> ({t.newTab})</span>
            </a>
          </div>
        </div>
      ) : null}
      {evidence.length > 0 ? <>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-1.5 text-xs font-semibold text-brand hover:underline"
      >
        <BookOpen aria-hidden="true" className="h-3.5 w-3.5" />
        {t.sources} ({evidence.length})
        <ChevronDown aria-hidden="true" className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-180")} />
      </button>
      <ol id={panelId} hidden={!open} className="mt-2 space-y-1.5">
        {evidence.map((s, i) => (
          <li key={`${s.title}-${i}`} className="flex gap-2 text-xs leading-snug">
            <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-brand-soft text-[0.65rem] font-bold text-brand">
              {i + 1}
            </span>
            <span className="min-w-0">
              {s.url ? (
                <a href={s.url} target="_blank" rel="noopener noreferrer" className="text-brand hover:underline">
                  {s.title}
                  <ExternalLink aria-hidden="true" className="ml-0.5 inline h-3 w-3 align-[-1px]" />
                  <span className="sr-only"> ({t.newTab})</span>
                </a>
              ) : (
                <span className="text-ink">{s.title}</span>
              )}
              {s.sourceType || s.publishedOn ? (
                <span className="mt-0.5 block text-[0.65rem] text-ink-soft">
                  {[
                    s.sourceType ? (t.sourceKinds[s.sourceType] ?? null) : null,
                    s.platform && s.sourceType !== "video" && s.sourceType !== "transcript" ? (PLATFORMS[s.platform] ?? null) : null,
                    s.publishedOn ?? null,
                    s.timestampS !== undefined ? `${t.at} ${clock(s.timestampS)}` : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              ) : null}
              {s.file && !s.sourceType ? (
                <span className="mt-0.5 block font-mono text-[0.65rem] text-ink-soft">
                  <span className="sr-only">{t.sourceFile} </span>
                  {s.file}
                </span>
              ) : null}
              {s.snippet ? <span className="mt-0.5 block italic text-ink-soft">“{s.snippet}”</span> : null}
            </span>
          </li>
        ))}
      </ol>
      </> : null}
    </div>
  );
}
