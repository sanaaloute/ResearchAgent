"use client";

import { useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { FileText, Files, Loader2, MessageSquare, Send, Square } from "lucide-react";

import { api, type Citation, type ChatMessage } from "@/lib/api";
import { queryKeys, useConversation, useDocuments } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorState } from "@/components/shared/error-state";
import { Markdown } from "@/components/shared/markdown";
import { CitationList } from "@/components/shared/citation-viewer";
import { ConversationSidebar } from "@/components/chat/conversation-sidebar";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { toast } from "@/components/ui/toast";

interface StreamingState {
  userMessage: string;
  assistantText: string;
  citations: Citation[];
  interrupted: boolean;
}

/**
 * Per-message document scope: a popover with checkboxes over the workspace
 * documents. An empty selection means the whole workspace (no field sent).
 */
function DocumentScopePicker({
  workspaceId,
  selected,
  onChange,
  disabled,
}: {
  workspaceId: string;
  selected: Set<string>;
  onChange: (next: Set<string>) => void;
  disabled?: boolean;
}) {
  const documents = useDocuments(workspaceId, { limit: 500 });
  const docs = documents.data?.items ?? [];

  const toggle = (id: string) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    onChange(next);
  };

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="sm" className="h-7 gap-1.5 text-xs" disabled={disabled}>
          <Files className="h-3.5 w-3.5" />
          {selected.size > 0 ? `${selected.size} document${selected.size === 1 ? "" : "s"}` : "All documents"}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 p-2">
        <div className="mb-2 flex items-center justify-between px-1">
          <p className="text-xs font-medium text-muted-foreground">Answer from these documents</p>
          {selected.size > 0 && (
            <Button
              variant="ghost"
              size="sm"
              className="h-6 text-xs"
              onClick={() => onChange(new Set())}
            >
              Clear
            </Button>
          )}
        </div>
        <div className="max-h-64 space-y-0.5 overflow-y-auto">
          {documents.isLoading ? (
            <p className="px-1 py-2 text-sm text-muted-foreground">Loading documents…</p>
          ) : docs.length === 0 ? (
            <p className="px-1 py-2 text-sm text-muted-foreground">
              No documents in this workspace yet.
            </p>
          ) : (
            docs.map((doc) => (
              <label
                key={doc.id}
                className="flex cursor-pointer items-center gap-2 rounded px-1 py-1 text-sm hover:bg-muted"
              >
                <input
                  type="checkbox"
                  className="h-4 w-4 accent-primary"
                  checked={selected.has(doc.id)}
                  onChange={() => toggle(doc.id)}
                />
                <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                <span className="truncate">{doc.filename}</span>
              </label>
            ))
          )}
        </div>
        <p className="mt-2 px-1 text-xs text-muted-foreground">
          Nothing checked = search the whole workspace.
        </p>
      </PopoverContent>
    </Popover>
  );
}

function MessageBubble({ message }: { message: ChatMessage }) {
  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[80%] rounded-2xl rounded-br-sm bg-primary px-4 py-2.5 text-sm text-primary-foreground">
          <p className="whitespace-pre-wrap">{message.content}</p>
        </div>
      </div>
    );
  }
  return (
    <div className="flex items-start gap-3">
      <Avatar className="mt-1 h-7 w-7">
        <AvatarFallback className="bg-primary/10 text-xs text-primary">AI</AvatarFallback>
      </Avatar>
      <div className="min-w-0 max-w-[85%] space-y-2">
        <div className="rounded-2xl rounded-tl-sm border bg-card px-4 py-3">
          <Markdown>{message.content}</Markdown>
        </div>
        {message.citations && message.citations.length > 0 && (
          <CitationList citations={message.citations} />
        )}
      </div>
    </div>
  );
}

export default function ConversationPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const queryClient = useQueryClient();
  const id = params.id;

  const conversation = useConversation(id);
  const workspaceId = conversation.data?.workspace_id ?? "";

  const [draft, setDraft] = useState("");
  const [streaming, setStreaming] = useState<StreamingState | null>(null);
  const [scopeIds, setScopeIds] = useState<Set<string>>(new Set());
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  // Document scope is per conversation/workspace.
  useEffect(() => setScopeIds(new Set()), [workspaceId, id]);

  // Auto-scroll on new content.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [conversation.data?.messages.length, streaming?.assistantText]);

  // Cancel any in-flight stream when leaving the page.
  useEffect(() => () => abortRef.current?.abort(), []);

  const send = async () => {
    const content = draft.trim();
    if (!content || streaming) return;
    setDraft("");
    const controller = new AbortController();
    abortRef.current = controller;
    setStreaming({ userMessage: content, assistantText: "", citations: [], interrupted: false });

    try {
      await api.conversations.sendMessage(
        id,
        content,
        {
          signal: controller.signal,
          onEvent: (event) => {
            if (event.type === "token" && event.content) {
              setStreaming((prev) =>
                prev ? { ...prev, assistantText: prev.assistantText + event.content } : prev,
              );
            } else if (event.type === "citations" && event.citations) {
              setStreaming((prev) => (prev ? { ...prev, citations: event.citations ?? [] } : prev));
            }
          },
        },
        scopeIds.size > 0 ? { document_ids: [...scopeIds] } : undefined,
      );
    } catch (err) {
      if (controller.signal.aborted) {
        setStreaming((prev) => (prev ? { ...prev, interrupted: true } : prev));
      } else {
        toast({
          title: "The answer was interrupted",
          description: err instanceof Error ? err.message : undefined,
          variant: "destructive",
        });
        setStreaming((prev) => (prev ? { ...prev, interrupted: true } : prev));
      }
      // Keep the partial answer visible briefly, then resync from the server.
      await new Promise((resolve) => setTimeout(resolve, 1500));
    } finally {
      abortRef.current = null;
      setStreaming(null);
      await queryClient.invalidateQueries({ queryKey: queryKeys.conversation(id) });
    }
  };

  const stop = () => abortRef.current?.abort();

  const messages = conversation.data?.messages ?? [];

  return (
    <AppShell>
      <div className="flex h-[calc(100vh-8rem)] gap-6">
        <ConversationSidebar
          workspaceId={workspaceId}
          onWorkspaceChange={(ws) => router.push(`/chat?workspace=${ws}`)}
          activeId={id}
          className="hidden md:flex"
        />

        <div className="flex min-w-0 flex-1 flex-col">
          {conversation.isLoading ? (
            <div className="flex-1 space-y-4">
              <Skeleton className="ml-auto h-12 w-2/3" />
              <Skeleton className="h-24 w-3/4" />
              <Skeleton className="ml-auto h-12 w-1/2" />
            </div>
          ) : conversation.isError ? (
            <div className="flex flex-1 items-center justify-center">
              <ErrorState
                title="Could not load this conversation"
                description={conversation.error instanceof Error ? conversation.error.message : undefined}
                onRetry={() => conversation.refetch()}
                retrying={conversation.isRefetching}
                className="w-full"
              />
            </div>
          ) : (
            <>
              <div className="flex-1 space-y-5 overflow-y-auto pr-2">
                {messages.length === 0 && !streaming ? (
                  <div className="flex h-full items-center justify-center">
                    <EmptyState
                      icon={MessageSquare}
                      title="No messages yet"
                      description="Ask anything about this workspace's documents."
                    />
                  </div>
                ) : (
                  <>
                    {messages.map((m) => (
                      <MessageBubble key={m.id} message={m} />
                    ))}
                  </>
                )}

                {streaming && (
                  <>
                    <div className="flex justify-end">
                      <div className="max-w-[80%] rounded-2xl rounded-br-sm bg-primary px-4 py-2.5 text-sm text-primary-foreground">
                        <p className="whitespace-pre-wrap">{streaming.userMessage}</p>
                      </div>
                    </div>
                    <div className="flex items-start gap-3">
                      <Avatar className={cn("mt-1 h-7 w-7", !streaming.interrupted && "animate-pulse")}>
                        <AvatarFallback className="bg-primary/10 text-xs text-primary">AI</AvatarFallback>
                      </Avatar>
                      <div className="min-w-0 max-w-[85%] space-y-2">
                        <div className="rounded-2xl rounded-tl-sm border bg-card px-4 py-3">
                          {streaming.assistantText ? (
                            <>
                              <Markdown>{streaming.assistantText}</Markdown>
                              {!streaming.interrupted && (
                                <span className="ml-0.5 inline-block h-4 w-2 animate-pulse bg-primary/60 align-text-bottom" />
                              )}
                            </>
                          ) : (
                            <p className="flex items-center gap-2 text-sm text-muted-foreground">
                              <Loader2 className="h-4 w-4 animate-spin" /> Thinking…
                            </p>
                          )}
                          {streaming.interrupted && (
                            <p className="mt-2 text-xs text-amber-600 dark:text-amber-400">
                              Response interrupted.
                            </p>
                          )}
                        </div>
                        {streaming.citations.length > 0 && (
                          <CitationList citations={streaming.citations} />
                        )}
                      </div>
                    </div>
                  </>
                )}
                <div ref={bottomRef} />
              </div>

              <div className="sticky bottom-0 mt-4 flex flex-col gap-1 rounded-lg border bg-card p-3">
                {workspaceId && (
                  <DocumentScopePicker
                    workspaceId={workspaceId}
                    selected={scopeIds}
                    onChange={setScopeIds}
                    disabled={Boolean(streaming)}
                  />
                )}
                <div className="flex items-end gap-2">
                  <Textarea
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        void send();
                      }
                    }}
                    rows={2}
                    placeholder="Ask a question… (Enter to send, Shift+Enter for a new line)"
                    disabled={Boolean(streaming)}
                    className="min-h-0 resize-none border-0 shadow-none focus-visible:ring-0"
                  />
                  {streaming ? (
                    <Button variant="outline" size="icon" onClick={stop} aria-label="Stop generating">
                      <Square className="h-4 w-4" />
                    </Button>
                  ) : (
                    <Button
                      size="icon"
                      onClick={() => void send()}
                      disabled={!draft.trim()}
                      aria-label="Send message"
                    >
                      <Send className="h-4 w-4" />
                    </Button>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </AppShell>
  );
}
