"use client";

import { FileText, Globe, MapPin, Quote } from "lucide-react";

import type { Citation } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

/** Human-readable label for a citation source. */
export function citationSourceLabel(citation: Citation): string {
  if (citation.file) return citation.file;
  if (citation.source_id.startsWith("web-")) return `Web source ${citation.source_id}`;
  return citation.source_id;
}

/**
 * Popover showing a citation's verbatim excerpt, source and location.
 * Wrap any trigger element; used by CitationRef and the sources row.
 */
export function CitationViewer({
  citation,
  index,
  children,
}: {
  citation: Citation;
  /** 1-based number shown in the popover header. */
  index: number;
  children: React.ReactNode;
}) {
  return (
    <Popover>
      <PopoverTrigger asChild>{children}</PopoverTrigger>
      <PopoverContent className="w-96 max-w-[calc(100vw-2rem)] space-y-3" collisionPadding={12}>
        <div className="flex items-center gap-2">
          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold text-primary">
            {index}
          </span>
          <div className="flex min-w-0 items-center gap-1.5 text-sm font-medium">
            {citation.source_id.startsWith("web-") ? (
              <Globe className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            ) : (
              <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            )}
            <span className="truncate">{citationSourceLabel(citation)}</span>
          </div>
        </div>
        {citation.location && (
          <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <MapPin className="h-3 w-3 shrink-0" />
            <span className="truncate">{citation.location}</span>
          </div>
        )}
        <div className="rounded-md border bg-muted/50 p-3">
          <div className="mb-1.5 flex items-center gap-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            <Quote className="h-3 w-3" /> Verbatim excerpt
          </div>
          <p className="max-h-48 overflow-y-auto whitespace-pre-wrap text-xs leading-relaxed">
            {citation.excerpt}
          </p>
        </div>
      </PopoverContent>
    </Popover>
  );
}

/** Inline superscript reference like `[1]` that opens the CitationViewer. */
export function CitationRef({
  citation,
  index,
  className,
}: {
  citation: Citation;
  index: number;
  className?: string;
}) {
  return (
    <CitationViewer citation={citation} index={index}>
      <button
        type="button"
        aria-label={`Citation ${index}: ${citationSourceLabel(citation)}`}
        className={cn(
          "mx-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-sm bg-primary/10 px-1 align-super text-[10px] font-semibold text-primary transition-colors hover:bg-primary/20",
          className,
        )}
      >
        {index}
      </button>
    </CitationViewer>
  );
}

/** Numbered source chips rendered under an assistant answer or claim. */
export function CitationList({
  citations,
  className,
}: {
  citations: Citation[];
  className?: string;
}) {
  if (!citations.length) return null;
  return (
    <div className={cn("flex flex-wrap items-center gap-1.5", className)}>
      <span className="text-xs font-medium text-muted-foreground">Sources:</span>
      {citations.map((citation, i) => (
        <CitationViewer key={`${citation.source_id}-${i}`} citation={citation} index={i + 1}>
          <button
            type="button"
            className="inline-flex max-w-48 items-center gap-1 rounded-full border bg-card px-2 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
          >
            <span className="font-semibold text-primary">{i + 1}</span>
            <span className="truncate">{citationSourceLabel(citation)}</span>
          </button>
        </CitationViewer>
      ))}
    </div>
  );
}
