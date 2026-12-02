import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

const elements = [
  "p", "strong", "em", "br", "ul", "ol", "li", "a", "code", "pre",
  "h1", "h2", "h3", "h4", "h5", "h6", "table", "thead", "tbody", "tr", "th", "td",
];

const heading: Components["h1"] = ({ children }) => (
  <h3 className="text-[0.95rem] font-semibold">{children}</h3>
);

const components: Components = {
  a: ({ href, children }) => href ? (
    <a
      href={href}
      {...(href.startsWith("mailto:") ? {} : { target: "_blank", rel: "noopener noreferrer" })}
      className="text-brand underline underline-offset-2"
    >
      {children}
    </a>
  ) : <>{children}</>,
  h1: heading, h2: heading, h3: heading, h4: heading, h5: heading, h6: heading,
  ul: ({ children }) => <ul className="list-disc space-y-1 ps-5">{children}</ul>,
  ol: ({ children, start }) => <ol start={start} className="list-decimal space-y-1 ps-5">{children}</ol>,
  p: ({ children }) => <p className="whitespace-pre-line">{children}</p>,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  pre: ({ children }) => <pre className="whitespace-pre-wrap rounded bg-band px-2 py-1">{children}</pre>,
  code: ({ children }) => <code className="rounded bg-band px-0.5 text-[0.88em]">{children}</code>,
  table: ({ children }) => (
    <div className="max-w-full overflow-x-auto rounded border border-line-soft">
      <table className="w-full border-collapse text-left text-sm">{children}</table>
    </div>
  ),
  th: ({ children }) => <th scope="col" className="border-b border-line-soft bg-band px-2 py-1.5">{children}</th>,
  td: ({ children }) => <td className="border-b border-line-soft px-2 py-1.5 align-top">{children}</td>,
};

function safeLink(url: string): string | undefined {
  if (/^mailto:[^\s@?#]+@[^\s@?#]+$/i.test(url)) return url;
  if (!/^https?:\/\//i.test(url)) return undefined;
  try {
    const parsed = new URL(url);
    return parsed.username || parsed.password ? undefined : parsed.href;
  } catch {
    return undefined;
  }
}

/** Shared renderer for live and restored assistant messages. Markdown never becomes raw HTML. */
export function AssistantMarkdown({ text }: { text: string }) {
  return (
    <div className="min-w-0 space-y-2 [overflow-wrap:anywhere] [&_li>p+p]:mt-1">
      <Markdown skipHtml allowedElements={elements} unwrapDisallowed urlTransform={safeLink}
        remarkPlugins={[remarkGfm]} components={components}>
        {text}
      </Markdown>
    </div>
  );
}
