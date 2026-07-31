"use client";

import { useMemo } from "react";

import { useOrgs, useWorkspaces } from "@/lib/hooks";
import type { Workspace } from "@/lib/api";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";

export interface WorkspaceOption extends Workspace {
  orgName?: string;
}

/** All workspaces the caller can see, enriched with their organization name. */
export function useWorkspaceOptions() {
  const orgs = useOrgs();
  const workspaces = useWorkspaces();

  const options = useMemo<WorkspaceOption[]>(() => {
    const orgNameById = new Map((orgs.data?.items ?? []).map((o) => [o.id, o.name]));
    return (workspaces.data?.items ?? []).map((w) => ({
      ...w,
      orgName: orgNameById.get(w.org_id),
    }));
  }, [orgs.data, workspaces.data]);

  return {
    options,
    isLoading: orgs.isLoading || workspaces.isLoading,
    isError: workspaces.isError,
    refetch: workspaces.refetch,
  };
}

/**
 * Workspace selector used at the top of library pages (Documents, Research,
 * Chat, Reports). Selection is lifted via `value`/`onChange`.
 */
export function WorkspacePicker({
  value,
  onChange,
  placeholder = "Select a workspace",
  className,
}: {
  value?: string;
  onChange: (workspaceId: string) => void;
  placeholder?: string;
  className?: string;
}) {
  const { options, isLoading } = useWorkspaceOptions();

  if (isLoading) return <Skeleton className={className ?? "h-9 w-64"} />;

  return (
    <Select value={value ?? ""} onValueChange={onChange}>
      <SelectTrigger className={className ?? "w-64"}>
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent>
        {options.map((w) => (
          <SelectItem key={w.id} value={w.id}>
            {w.orgName ? `${w.orgName} / ` : ""}
            {w.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
