"use client";

import { Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { MessageSquare } from "lucide-react";

import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { EmptyState } from "@/components/shared/empty-state";
import { ConversationSidebar } from "@/components/chat/conversation-sidebar";
import { Skeleton } from "@/components/ui/skeleton";

function ChatIndexInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const workspaceId = searchParams.get("workspace") ?? "";

  return (
    <AppShell>
      <div className="flex h-[calc(100vh-8rem)] gap-6">
        <ConversationSidebar
          workspaceId={workspaceId}
          onWorkspaceChange={(id) => router.replace(`/chat?workspace=${id}`)}
          className="hidden md:flex"
        />
        <div className="flex min-w-0 flex-1 flex-col gap-6">
          <PageHeader title="Chat" description="Ask questions — every answer cites its sources." />
          <div className="flex flex-1 items-center justify-center">
            <EmptyState
              icon={MessageSquare}
              title="Select a conversation"
              description="Pick a conversation from the list, or start a new one."
              className="w-full"
            />
          </div>
        </div>
      </div>
    </AppShell>
  );
}

export default function ChatPage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-4 p-8">
          <Skeleton className="h-9 w-48" />
          <Skeleton className="h-64 w-full" />
        </div>
      }
    >
      <ChatIndexInner />
    </Suspense>
  );
}
