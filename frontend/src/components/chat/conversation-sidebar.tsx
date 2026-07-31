"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { MessageSquare, Plus, Trash2 } from "lucide-react";

import { useConversations, useCreateConversation, useDeleteConversation } from "@/lib/hooks";
import { cn, formatDate } from "@/lib/utils";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorState } from "@/components/shared/error-state";
import { WorkspacePicker } from "@/components/shared/workspace-picker";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";

/**
 * Conversation sidebar shared by /chat and /chat/[id].
 * The workspace selection is lifted so the parent can keep it in the URL.
 */
export function ConversationSidebar({
  workspaceId,
  onWorkspaceChange,
  activeId,
  className,
}: {
  workspaceId: string;
  onWorkspaceChange: (workspaceId: string) => void;
  activeId?: string;
  className?: string;
}) {
  const router = useRouter();
  const conversations = useConversations(workspaceId);
  const create = useCreateConversation(workspaceId);
  const remove = useDeleteConversation(workspaceId);
  const [deleteId, setDeleteId] = useState<string | null>(null);

  const startNewChat = async () => {
    if (!workspaceId) {
      toast({ title: "Select a workspace first", variant: "destructive" });
      return;
    }
    try {
      const conversation = await create.mutateAsync({
        title: `Chat ${new Date().toLocaleDateString()}`,
      });
      router.push(`/chat/${conversation.id}`);
    } catch (err) {
      toast({
        title: "Could not create conversation",
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    }
  };

  return (
    <aside className={cn("flex w-72 shrink-0 flex-col gap-3 border-r pr-4", className)}>
      <WorkspacePicker
        value={workspaceId || undefined}
        onChange={onWorkspaceChange}
        className="w-full"
      />
      <Button onClick={startNewChat} disabled={!workspaceId || create.isPending}>
        <Plus /> New chat
      </Button>

      {!workspaceId ? (
        <EmptyState
          icon={MessageSquare}
          title="Select a workspace"
          description="Conversations live inside a workspace."
        />
      ) : conversations.isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 5 }).map((_, i) => (
            <Skeleton key={i} className="h-10 w-full" />
          ))}
        </div>
      ) : conversations.isError ? (
        <ErrorState
          title="Could not load conversations"
          onRetry={() => conversations.refetch()}
          retrying={conversations.isRefetching}
        />
      ) : !conversations.data?.items.length ? (
        <EmptyState
          icon={MessageSquare}
          title="No conversations yet"
          description="Start a new chat — every answer is grounded in the workspace documents."
        />
      ) : (
        <nav className="flex-1 space-y-1 overflow-y-auto">
          {conversations.data.items.map((c) => (
            <div
              key={c.id}
              className={cn(
                "group flex items-center gap-1 rounded-md pr-1 text-sm transition-colors",
                activeId === c.id
                  ? "bg-accent text-accent-foreground"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
            >
              <Link href={`/chat/${c.id}`} className="min-w-0 flex-1 px-3 py-2">
                <p className="truncate font-medium">{c.title || "Untitled chat"}</p>
                <p className="text-xs text-muted-foreground">{formatDate(c.created_at)}</p>
              </Link>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7 shrink-0 opacity-0 transition-opacity group-hover:opacity-100"
                onClick={() => setDeleteId(c.id)}
                aria-label={`Delete ${c.title || "conversation"}`}
              >
                <Trash2 className="h-3.5 w-3.5 text-destructive" />
              </Button>
            </div>
          ))}
        </nav>
      )}

      <ConfirmDialog
        open={deleteId !== null}
        onOpenChange={(open) => !open && setDeleteId(null)}
        title="Delete this conversation?"
        description="Its messages will be removed. This cannot be undone."
        confirmLabel="Delete conversation"
        destructive
        onConfirm={async () => {
          if (!deleteId) return;
          try {
            await remove.mutateAsync(deleteId);
            toast({ title: "Conversation deleted", variant: "success" });
            if (deleteId === activeId) router.push(`/chat?workspace=${workspaceId}`);
          } catch (err) {
            toast({
              title: "Could not delete conversation",
              description: err instanceof Error ? err.message : undefined,
              variant: "destructive",
            });
            throw err;
          }
        }}
      />
    </aside>
  );
}
