"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { cn } from "@/lib/utils";

/**
 * Markdown renderer (react-markdown + GFM) styled with the app design tokens.
 * Used for research reports, document previews and chat messages.
 */
export function Markdown({ children, className }: { children: string; className?: string }) {
  return (
    <div className={cn("text-sm leading-relaxed", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: (p) => <h1 className="mb-4 mt-6 text-xl font-bold tracking-tight" {...p} />,
          h2: (p) => <h2 className="mb-3 mt-6 border-b pb-2 text-lg font-semibold" {...p} />,
          h3: (p) => <h3 className="mb-2 mt-5 text-base font-semibold" {...p} />,
          h4: (p) => <h4 className="mb-2 mt-4 text-sm font-semibold" {...p} />,
          p: (p) => <p className="mb-3 last:mb-0" {...p} />,
          ul: (p) => <ul className="mb-3 list-disc space-y-1 pl-6" {...p} />,
          ol: (p) => <ol className="mb-3 list-decimal space-y-1 pl-6" {...p} />,
          li: (p) => <li className="leading-relaxed" {...p} />,
          blockquote: (p) => (
            <blockquote
              className="mb-3 border-l-4 border-primary/30 bg-muted/50 px-4 py-2 italic text-muted-foreground"
              {...p}
            />
          ),
          code: ({ className: codeClass, children: codeChildren, ...p }) => (
            <code
              className={cn(
                "rounded bg-muted px-1.5 py-0.5 font-mono text-[0.85em]",
                codeClass,
              )}
              {...p}
            >
              {codeChildren}
            </code>
          ),
          pre: (p) => (
            <pre
              className="mb-3 overflow-x-auto rounded-md border bg-muted p-4 font-mono text-xs [&_code]:bg-transparent [&_code]:p-0"
              {...p}
            />
          ),
          a: (p) => (
            <a
              className="font-medium text-primary underline underline-offset-4 hover:text-primary/80"
              target="_blank"
              rel="noreferrer"
              {...p}
            />
          ),
          table: (p) => (
            <div className="mb-3 overflow-x-auto">
              <table className="w-full border-collapse text-sm" {...p} />
            </div>
          ),
          th: (p) => (
            <th className="border bg-muted px-3 py-2 text-left font-semibold" {...p} />
          ),
          td: (p) => <td className="border px-3 py-2" {...p} />,
          hr: () => <hr className="my-6 border-border" />,
          strong: (p) => <strong className="font-semibold" {...p} />,
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
