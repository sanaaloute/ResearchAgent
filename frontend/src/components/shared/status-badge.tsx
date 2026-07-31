"use client";

import { Loader2 } from "lucide-react";

import { documentStatusMeta, researchStatusMeta } from "@/lib/research-status";
import type { DocumentStatus, ResearchStatus } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";

export function ResearchStatusBadge({
  status,
  className,
}: {
  status: ResearchStatus | string;
  className?: string;
}) {
  const meta = researchStatusMeta(status);
  return (
    <Badge variant={meta.variant} className={cn("gap-1", className)}>
      {meta.isActive && <Loader2 className="h-3 w-3 animate-spin" />}
      {meta.label}
    </Badge>
  );
}

export function DocumentStatusBadge({
  status,
  className,
}: {
  status: DocumentStatus | string;
  className?: string;
}) {
  const meta = documentStatusMeta(status);
  return (
    <Badge variant={meta.variant} className={cn("gap-1", className)}>
      {meta.isActive && <Loader2 className="h-3 w-3 animate-spin" />}
      {meta.label}
    </Badge>
  );
}
