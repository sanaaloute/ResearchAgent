"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { motion } from "framer-motion";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  Eye,
  FileText,
  Files,
  Folder as FolderIcon,
  FolderInput,
  FolderPlus,
  Loader2,
  MoreHorizontal,
  Pencil,
  RefreshCw,
  Search,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";

import {
  useCreateFolder,
  useDeleteDocument,
  useDeleteFolder,
  useDocumentPreview,
  useDocuments,
  useFolders,
  useMoveDocuments,
  useReindexDocument,
  useUpdateFolder,
  useUploadDocument,
} from "@/lib/hooks";
import type { DocumentListParams, Folder, ResearchDocument } from "@/lib/api";
import { buildFolderTree, flattenTree, folderPath, type FolderNode } from "@/lib/folders";
import { cn, formatBytes, formatDate } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorState } from "@/components/shared/error-state";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { DocumentStatusBadge } from "@/components/shared/status-badge";
import { Markdown } from "@/components/shared/markdown";
import { WorkspacePicker } from "@/components/shared/workspace-picker";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "@/components/ui/toast";

const ALLOWED_EXTENSIONS = [".md", ".markdown", ".txt", ".pdf", ".docx", ".html"];
const DEFAULT_MAX_UPLOAD_MB = 50;
const MAX_UPLOAD_MB = Number(process.env.NEXT_PUBLIC_MAX_UPLOAD_MB ?? DEFAULT_MAX_UPLOAD_MB);
const MAX_FILE_SIZE = MAX_UPLOAD_MB * 1024 * 1024;

/** Sent as `folder_id` for the "My documents" root view (docs with no folder). */
const ROOT_FOLDER_PARAM = "root";
/** Server-side sort; other accepted values: "name_asc", "size_desc". */
const DOCUMENT_SORT = "created_at_desc";

// ---------------------------------------------------------------------------
// Uploads
// ---------------------------------------------------------------------------

type UploadStatus = "queued" | "uploading" | "done" | "failed" | "rejected";

interface UploadItem {
  id: string;
  file: File;
  status: UploadStatus;
  error?: string;
}

function validateFile(file: File): string | null {
  const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
  if (!ALLOWED_EXTENSIONS.includes(ext)) {
    return `Unsupported type "${ext || "unknown"}" — allowed: ${ALLOWED_EXTENSIONS.join(" ")}`;
  }
  if (file.size > MAX_FILE_SIZE) {
    return `Too large (${formatBytes(file.size)}) — maximum is ${formatBytes(MAX_FILE_SIZE)}`;
  }
  return null;
}

function UploadDropzone({
  workspaceId,
  folderId,
}: {
  workspaceId: string;
  /** Folder the uploaded files are filed into; null = root. */
  folderId: string | null;
}) {
  const upload = useUploadDocument(workspaceId);
  const move = useMoveDocuments(workspaceId);
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);
  const [items, setItems] = useState<UploadItem[]>([]);
  const uploadingRef = useRef(false);

  const runQueue = useCallback(
    async (queue: UploadItem[]) => {
      if (uploadingRef.current) return;
      uploadingRef.current = true;
      let succeeded = 0;
      let failed = 0;
      for (const item of queue) {
        if (item.status !== "queued") continue;
        setItems((prev) => prev.map((p) => (p.id === item.id ? { ...p, status: "uploading" } : p)));
        try {
          const doc = await upload.mutateAsync(item.file);
          // The upload endpoint does not accept a folder — file the new
          // document into the current folder right after the upload.
          if (folderId) {
            try {
              await move.mutateAsync({ document_ids: [doc.id], folder_id: folderId });
            } catch (err) {
              toast({
                title: `Uploaded "${item.file.name}" but could not move it into the folder`,
                description: err instanceof Error ? err.message : undefined,
                variant: "destructive",
              });
            }
          }
          succeeded += 1;
          setItems((prev) => prev.map((p) => (p.id === item.id ? { ...p, status: "done" } : p)));
        } catch (err) {
          failed += 1;
          setItems((prev) =>
            prev.map((p) =>
              p.id === item.id
                ? { ...p, status: "failed", error: err instanceof Error ? err.message : "Upload failed" }
                : p,
            ),
          );
        }
      }
      uploadingRef.current = false;
      if (succeeded || failed) {
        toast({
          title: `Uploaded ${succeeded} file${succeeded === 1 ? "" : "s"}`,
          description: failed ? `${failed} failed — see the list below.` : undefined,
          variant: failed ? "destructive" : "success",
        });
      }
    },
    [upload, move, folderId],
  );

  const acceptFiles = (files: FileList | File[]) => {
    const next: UploadItem[] = Array.from(files).map((file) => {
      const problem = validateFile(file);
      return {
        id: `${file.name}-${file.size}-${crypto.randomUUID()}`,
        file,
        status: problem ? "rejected" : "queued",
        error: problem ?? undefined,
      };
    });
    setItems((prev) => [...prev, ...next]);
    void runQueue(next);
  };

  const busy = items.some((i) => i.status === "uploading" || i.status === "queued");

  return (
    <div className="space-y-3">
      <div
        role="button"
        tabIndex={0}
        aria-label="Upload documents"
        onClick={() => inputRef.current?.click()}
        onKeyDown={(e) => e.key === "Enter" && inputRef.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          acceptFiles(e.dataTransfer.files);
        }}
        className={cn(
          "flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed px-6 py-10 text-center transition-colors",
          dragOver ? "border-primary bg-primary/5" : "border-muted-foreground/25 hover:border-primary/50",
        )}
      >
        <UploadCloud className="h-8 w-8 text-muted-foreground" />
        <p className="text-sm font-medium">Drag &amp; drop files here, or click to browse</p>
        <p className="text-xs text-muted-foreground">
          {ALLOWED_EXTENSIONS.join(" ")} — up to {formatBytes(MAX_FILE_SIZE)} each
          {folderId ? " — uploads are filed into the current folder" : ""}
        </p>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ALLOWED_EXTENSIONS.join(",")}
          className="hidden"
          onChange={(e) => {
            if (e.target.files?.length) acceptFiles(e.target.files);
            e.target.value = "";
          }}
        />
      </div>

      {items.length > 0 && (
        <div className="rounded-lg border">
          <div className="flex items-center justify-between border-b px-4 py-2">
            <p className="text-xs font-medium text-muted-foreground">Uploads</p>
            <Button
              variant="ghost"
              size="sm"
              disabled={busy}
              onClick={() => setItems([])}
              className="h-7 text-xs"
            >
              Clear list
            </Button>
          </div>
          <ul className="divide-y">
            {items.map((item) => (
              <li key={item.id} className="flex items-center justify-between gap-4 px-4 py-2 text-sm">
                <div className="flex min-w-0 items-center gap-2">
                  <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <span className="truncate">{item.file.name}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {formatBytes(item.file.size)}
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {item.status === "queued" && (
                    <Badge variant="secondary" className="gap-1">
                      <Clock className="h-3 w-3" /> Queued
                    </Badge>
                  )}
                  {item.status === "uploading" && (
                    <Badge variant="default" className="gap-1">
                      <Loader2 className="h-3 w-3 animate-spin" /> Uploading
                    </Badge>
                  )}
                  {item.status === "done" && <Badge variant="success">Uploaded</Badge>}
                  {(item.status === "failed" || item.status === "rejected") && (
                    <Badge variant="destructive" title={item.error}>
                      {item.status === "rejected" ? "Rejected" : "Failed"}
                    </Badge>
                  )}
                  {(item.status === "failed" || item.status === "rejected") && (
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-7 w-7"
                      title={item.error}
                      onClick={() => setItems((prev) => prev.filter((p) => p.id !== item.id))}
                    >
                      <X className="h-3.5 w-3.5" />
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Folder sidebar
// ---------------------------------------------------------------------------

/** Small inline create/rename form used inside the folder tree. */
function InlineNameForm({
  initial = "",
  placeholder,
  pending,
  onSubmit,
  onCancel,
}: {
  initial?: string;
  placeholder: string;
  pending?: boolean;
  onSubmit: (name: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [name, setName] = useState(initial);
  return (
    <form
      className="flex items-center gap-1 py-0.5 pr-1"
      onSubmit={async (e) => {
        e.preventDefault();
        if (name.trim()) await onSubmit(name.trim());
      }}
    >
      <Input
        autoFocus
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder={placeholder}
        className="h-7 min-w-0 flex-1 text-sm"
        onKeyDown={(e) => e.key === "Escape" && onCancel()}
      />
      <Button
        type="submit"
        variant="ghost"
        size="icon"
        className="h-7 w-7 shrink-0"
        disabled={pending || !name.trim()}
        aria-label="Confirm"
      >
        <Check className="h-3.5 w-3.5" />
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="h-7 w-7 shrink-0"
        onClick={onCancel}
        aria-label="Cancel"
      >
        <X className="h-3.5 w-3.5" />
      </Button>
    </form>
  );
}

function FolderSidebar({
  workspaceId,
  activeFolderId,
  onSelect,
  className,
}: {
  workspaceId: string;
  activeFolderId: string | null;
  onSelect: (folderId: string | null) => void;
  className?: string;
}) {
  const folders = useFolders(workspaceId);
  const createFolder = useCreateFolder(workspaceId);
  const updateFolder = useUpdateFolder(workspaceId);
  const deleteFolder = useDeleteFolder(workspaceId);

  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  /** Parent of the folder being created; `null` parent = top level. */
  const [creating, setCreating] = useState<{ parentId: string | null } | null>(null);
  const [renaming, setRenaming] = useState<Folder | null>(null);
  const [deleting, setDeleting] = useState<Folder | null>(null);

  const tree = useMemo(() => buildFolderTree(folders.data ?? []), [folders.data]);

  // Keep the ancestors of the active folder expanded.
  useEffect(() => {
    if (!activeFolderId || !folders.data) return;
    const ancestors = folderPath(folders.data, activeFolderId).map((f) => f.id);
    setExpanded((prev) => {
      const next = new Set(prev);
      for (const id of ancestors) next.add(id);
      return next;
    });
  }, [activeFolderId, folders.data]);

  const toggle = (id: string) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const submitCreate = async (parentId: string | null, name: string) => {
    try {
      const folder = await createFolder.mutateAsync({ name, parent_id: parentId });
      if (parentId) setExpanded((prev) => new Set(prev).add(parentId));
      setCreating(null);
      onSelect(folder.id);
    } catch (err) {
      toast({
        title: "Could not create folder",
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    }
  };

  const submitRename = async (name: string) => {
    if (!renaming) return;
    try {
      await updateFolder.mutateAsync({ id: renaming.id, name });
      setRenaming(null);
    } catch (err) {
      toast({
        title: "Could not rename folder",
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    }
  };

  const actionButton = (
    label: string,
    onClick: () => void,
    icon: React.ReactNode,
    danger = false,
  ) => (
    <Button
      variant="ghost"
      size="icon"
      className="h-6 w-6 shrink-0 opacity-0 transition-opacity group-hover:opacity-100"
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      aria-label={label}
      title={label}
    >
      <span className={danger ? "text-destructive" : undefined}>{icon}</span>
    </Button>
  );

  const renderNode = (node: FolderNode, depth: number): React.ReactNode => {
    const isActive = node.id === activeFolderId;
    const isOpen = expanded.has(node.id);
    return (
      <div key={node.id}>
        <div
          className={cn(
            "group flex items-center gap-0.5 rounded-md pr-1 text-sm transition-colors",
            isActive
              ? "bg-accent text-accent-foreground"
              : "text-muted-foreground hover:bg-muted hover:text-foreground",
          )}
          style={{ paddingLeft: depth * 14 }}
        >
          {node.children.length > 0 ? (
            <Button
              variant="ghost"
              size="icon"
              className="h-6 w-6 shrink-0"
              onClick={() => toggle(node.id)}
              aria-label={isOpen ? `Collapse ${node.name}` : `Expand ${node.name}`}
            >
              {isOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
            </Button>
          ) : (
            <span className="w-6 shrink-0" />
          )}
          <button
            type="button"
            className="flex min-w-0 flex-1 items-center gap-2 px-1 py-1.5 text-left"
            onClick={() => onSelect(node.id)}
          >
            <FolderIcon className="h-4 w-4 shrink-0" />
            <span className="truncate">{node.name}</span>
          </button>
          {actionButton(`Rename ${node.name}`, () => setRenaming(node), <Pencil className="h-3.5 w-3.5" />)}
          {actionButton(
            `New subfolder in ${node.name}`,
            () => setCreating({ parentId: node.id }),
            <FolderPlus className="h-3.5 w-3.5" />,
          )}
          {actionButton(
            `Delete ${node.name}`,
            () => setDeleting(node),
            <Trash2 className="h-3.5 w-3.5" />,
            true,
          )}
        </div>

        {renaming?.id === node.id && (
          <div style={{ paddingLeft: (depth + 1) * 14 }}>
            <InlineNameForm
              initial={renaming.name}
              placeholder="Folder name"
              pending={updateFolder.isPending}
              onSubmit={submitRename}
              onCancel={() => setRenaming(null)}
            />
          </div>
        )}

        {isOpen && node.children.map((child) => renderNode(child, depth + 1))}

        {creating?.parentId === node.id && (
          <div style={{ paddingLeft: (depth + 1) * 14 }}>
            <InlineNameForm
              placeholder="New folder name"
              pending={createFolder.isPending}
              onSubmit={(name) => submitCreate(node.id, name)}
              onCancel={() => setCreating(null)}
            />
          </div>
        )}
      </div>
    );
  };

  return (
    <aside className={cn("flex shrink-0 flex-col gap-2", className)}>
      <p className="px-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">
        Folders
      </p>

      <div
        className={cn(
          "group flex items-center gap-0.5 rounded-md pr-1 text-sm transition-colors",
          activeFolderId === null
            ? "bg-accent text-accent-foreground"
            : "text-muted-foreground hover:bg-muted hover:text-foreground",
        )}
      >
        <span className="w-6 shrink-0" />
        <button
          type="button"
          className="flex min-w-0 flex-1 items-center gap-2 px-1 py-1.5 text-left font-medium"
          onClick={() => onSelect(null)}
        >
          <Files className="h-4 w-4 shrink-0" />
          <span className="truncate">My documents</span>
        </button>
        {actionButton(
          "New folder",
          () => setCreating({ parentId: null }),
          <FolderPlus className="h-3.5 w-3.5" />,
        )}
      </div>

      {creating?.parentId === null && (
        <div className="pl-6">
          <InlineNameForm
            placeholder="New folder name"
            pending={createFolder.isPending}
            onSubmit={(name) => submitCreate(null, name)}
            onCancel={() => setCreating(null)}
          />
        </div>
      )}

      {folders.isLoading ? (
        <div className="space-y-2 pt-1">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-7 w-full" />
          ))}
        </div>
      ) : folders.isError ? (
        <ErrorState
          title="Could not load folders"
          onRetry={() => folders.refetch()}
          retrying={folders.isRefetching}
        />
      ) : (
        <nav className="space-y-0.5">{tree.map((node) => renderNode(node, 0))}</nav>
      )}

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={`Delete folder "${deleting?.name}"?`}
        description="Only empty folders can be deleted. This cannot be undone."
        confirmLabel="Delete folder"
        destructive
        onConfirm={async () => {
          if (!deleting) return;
          try {
            await deleteFolder.mutateAsync(deleting.id);
            toast({ title: "Folder deleted", variant: "success" });
            if (deleting.id === activeFolderId) onSelect(null);
          } catch (err) {
            // 409 — folder still contains documents or subfolders.
            toast({
              title: "Could not delete folder",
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

// ---------------------------------------------------------------------------
// Move-to-folder dialog (shared by bulk action and per-row action)
// ---------------------------------------------------------------------------

function MoveDocumentsDialog({
  workspaceId,
  documentIds,
  open,
  onOpenChange,
}: {
  workspaceId: string;
  documentIds: string[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const folders = useFolders(workspaceId);
  const move = useMoveDocuments(workspaceId);
  const flat = useMemo(() => flattenTree(buildFolderTree(folders.data ?? [])), [folders.data]);

  const pick = async (folderId: string | null) => {
    try {
      await move.mutateAsync({ document_ids: documentIds, folder_id: folderId });
      toast({
        title: `Moved ${documentIds.length} document${documentIds.length === 1 ? "" : "s"}`,
        variant: "success",
      });
      onOpenChange(false);
    } catch (err) {
      toast({
        title: "Could not move documents",
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>
            Move {documentIds.length} document{documentIds.length === 1 ? "" : "s"} to…
          </DialogTitle>
          <DialogDescription>Pick a destination folder.</DialogDescription>
        </DialogHeader>
        <div className="max-h-72 space-y-0.5 overflow-y-auto">
          <button
            type="button"
            disabled={move.isPending}
            onClick={() => void pick(null)}
            className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted"
          >
            <Files className="h-4 w-4 shrink-0 text-muted-foreground" />
            My documents (no folder)
          </button>
          {flat.map(({ node, depth }) => (
            <button
              key={node.id}
              type="button"
              disabled={move.isPending}
              onClick={() => void pick(node.id)}
              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted"
              style={{ paddingLeft: 8 + depth * 14 }}
            >
              <FolderIcon className="h-4 w-4 shrink-0 text-muted-foreground" />
              <span className="truncate">{node.name}</span>
            </button>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Document preview
// ---------------------------------------------------------------------------

function PreviewDialog({
  document: doc,
  open,
  onOpenChange,
}: {
  document: ResearchDocument | null;
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const preview = useDocumentPreview(doc?.id ?? "", { enabled: open && Boolean(doc) });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex h-[80vh] max-w-3xl flex-col">
        <DialogHeader>
          <DialogTitle className="truncate">{doc?.filename}</DialogTitle>
          <DialogDescription>Parsed content as indexed for retrieval.</DialogDescription>
        </DialogHeader>
        {preview.isLoading ? (
          <div className="space-y-3">
            <Skeleton className="h-5 w-2/3" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-1/2" />
          </div>
        ) : preview.isError ? (
          <ErrorState
            title="Preview unavailable"
            description={
              preview.error instanceof Error ? preview.error.message : "The document may still be parsing."
            }
            onRetry={() => preview.refetch()}
            retrying={preview.isRefetching}
          />
        ) : preview.data ? (
          <Tabs defaultValue="rendered" className="flex min-h-0 flex-1 flex-col">
            <TabsList>
              <TabsTrigger value="rendered">Rendered</TabsTrigger>
              <TabsTrigger value="chunks">Chunks ({preview.data.chunks.length})</TabsTrigger>
            </TabsList>
            <TabsContent value="rendered" className="min-h-0 flex-1 overflow-y-auto pr-2 pt-4">
              <Markdown>{preview.data.markdown}</Markdown>
            </TabsContent>
            <TabsContent value="chunks" className="min-h-0 flex-1 overflow-y-auto pr-2 pt-4">
              <ul className="space-y-3">
                {preview.data.chunks.map((chunk) => (
                  <li key={chunk.index} className="rounded-md border p-3">
                    <p className="mb-1.5 text-xs font-medium text-muted-foreground">
                      Chunk {chunk.index}
                      {chunk.heading_path?.length ? ` — ${chunk.heading_path.join(" › ")}` : ""}
                    </p>
                    <p className="whitespace-pre-wrap rounded bg-muted/50 p-2 text-xs leading-relaxed">
                      {chunk.text}
                    </p>
                  </li>
                ))}
              </ul>
            </TabsContent>
          </Tabs>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Document list for one folder
// ---------------------------------------------------------------------------

function DocumentsLibrary({
  workspaceId,
  folderId,
}: {
  workspaceId: string;
  /** Current folder; null = "My documents" root view. */
  folderId: string | null;
}) {
  const [searchInput, setSearchInput] = useState("");
  const [q, setQ] = useState("");

  // Debounce the filename search before it hits the API.
  useEffect(() => {
    const t = setTimeout(() => setQ(searchInput.trim()), 300);
    return () => clearTimeout(t);
  }, [searchInput]);

  const listParams = useMemo<DocumentListParams>(
    () => ({
      folder_id: folderId ?? ROOT_FOLDER_PARAM,
      q: q || undefined,
      sort: DOCUMENT_SORT,
    }),
    [folderId, q],
  );

  const documents = useDocuments(workspaceId, listParams);
  const reindex = useReindexDocument(workspaceId);
  const remove = useDeleteDocument(workspaceId);

  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [previewTarget, setPreviewTarget] = useState<ResearchDocument | null>(null);
  const [reindexTarget, setReindexTarget] = useState<ResearchDocument | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ResearchDocument | null>(null);
  const [moveIds, setMoveIds] = useState<string[] | null>(null);
  const [bulkDeleteOpen, setBulkDeleteOpen] = useState(false);

  // Reset the selection when the view changes.
  useEffect(() => setSelected(new Set()), [workspaceId, folderId]);

  const items = documents.data?.items ?? [];
  const allSelected = items.length > 0 && items.every((d) => selected.has(d.id));

  const toggleAll = () =>
    setSelected(allSelected ? new Set() : new Set(items.map((d) => d.id)));

  const toggleOne = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const mutationError = (err: unknown) =>
    toast({
      title: "Action failed",
      description: err instanceof Error ? err.message : undefined,
      variant: "destructive",
    });

  return (
    <>
      <UploadDropzone workspaceId={workspaceId} folderId={folderId} />

      <div className="relative">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          placeholder="Search by filename…"
          className="pl-9"
          aria-label="Search documents by filename"
        />
      </div>

      {selected.size > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border bg-muted/40 px-3 py-2 text-sm">
          <span className="font-medium">{selected.size} selected</span>
          <Button size="sm" variant="outline" onClick={() => setMoveIds([...selected])}>
            <FolderInput /> Move to folder…
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="text-destructive hover:text-destructive"
            onClick={() => setBulkDeleteOpen(true)}
          >
            <Trash2 /> Delete selected
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>
            Clear
          </Button>
        </div>
      )}

      {documents.isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-12 w-full" />
          ))}
        </div>
      ) : documents.isError ? (
        <ErrorState
          title="Could not load documents"
          description={documents.error instanceof Error ? documents.error.message : undefined}
          onRetry={() => documents.refetch()}
          retrying={documents.isRefetching}
        />
      ) : !items.length ? (
        <EmptyState
          icon={Files}
          title={q ? "No matches" : "No documents here"}
          description={
            q
              ? `No filenames contain "${q}".`
              : "Upload source files above — they will be parsed, chunked and indexed for retrieval."
          }
        />
      ) : (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.25 }}
          className="overflow-x-auto rounded-lg border"
        >
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-10">
                  <input
                    type="checkbox"
                    aria-label="Select all documents"
                    checked={allSelected}
                    onChange={toggleAll}
                    className="h-4 w-4 accent-primary"
                  />
                </TableHead>
                <TableHead>Filename</TableHead>
                <TableHead>Size</TableHead>
                <TableHead>Chunks</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Uploaded</TableHead>
                <TableHead className="w-12" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((doc) => (
                <TableRow key={doc.id} data-state={selected.has(doc.id) ? "selected" : undefined}>
                  <TableCell>
                    <input
                      type="checkbox"
                      aria-label={`Select ${doc.filename}`}
                      checked={selected.has(doc.id)}
                      onChange={() => toggleOne(doc.id)}
                      className="h-4 w-4 accent-primary"
                    />
                  </TableCell>
                  <TableCell>
                    <div className="flex min-w-0 items-center gap-2">
                      <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                      <div className="min-w-0">
                        <p className="truncate font-medium">{doc.filename}</p>
                        {doc.error && (
                          <p className="truncate text-xs text-destructive" title={doc.error}>
                            {doc.error}
                          </p>
                        )}
                      </div>
                    </div>
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-muted-foreground">
                    {formatBytes(doc.size_bytes)}
                  </TableCell>
                  <TableCell className="text-muted-foreground">{doc.chunk_count}</TableCell>
                  <TableCell>
                    <DocumentStatusBadge status={doc.status} />
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-muted-foreground">
                    {formatDate(doc.created_at)}
                  </TableCell>
                  <TableCell>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button variant="ghost" size="icon" className="h-8 w-8">
                          <MoreHorizontal className="h-4 w-4" />
                          <span className="sr-only">Document actions</span>
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem onClick={() => setPreviewTarget(doc)}>
                          <Eye className="mr-2 h-4 w-4" /> Preview
                        </DropdownMenuItem>
                        <DropdownMenuItem onClick={() => setMoveIds([doc.id])}>
                          <FolderInput className="mr-2 h-4 w-4" /> Move to folder…
                        </DropdownMenuItem>
                        <DropdownMenuItem onClick={() => setReindexTarget(doc)}>
                          <RefreshCw className="mr-2 h-4 w-4" /> Reindex
                        </DropdownMenuItem>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem
                          className="text-destructive focus:text-destructive"
                          onClick={() => setDeleteTarget(doc)}
                        >
                          <Trash2 className="mr-2 h-4 w-4" /> Delete
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </motion.div>
      )}

      <PreviewDialog
        document={previewTarget}
        open={previewTarget !== null}
        onOpenChange={(open) => !open && setPreviewTarget(null)}
      />

      <MoveDocumentsDialog
        workspaceId={workspaceId}
        documentIds={moveIds ?? []}
        open={moveIds !== null}
        onOpenChange={(open) => {
          if (!open) {
            setMoveIds(null);
            setSelected(new Set());
          }
        }}
      />

      <ConfirmDialog
        open={reindexTarget !== null}
        onOpenChange={(open) => !open && setReindexTarget(null)}
        title={`Reindex "${reindexTarget?.filename}"?`}
        description="The document will be re-parsed and re-embedded. This can take a moment."
        confirmLabel="Reindex"
        onConfirm={async () => {
          if (!reindexTarget) return;
          try {
            await reindex.mutateAsync(reindexTarget.id);
            toast({ title: "Reindex started", variant: "success" });
          } catch (err) {
            mutationError(err);
            throw err;
          }
        }}
      />

      <ConfirmDialog
        open={deleteTarget !== null}
        onOpenChange={(open) => !open && setDeleteTarget(null)}
        title={`Delete "${deleteTarget?.filename}"?`}
        description="The file and its indexed chunks will be removed. This cannot be undone."
        confirmLabel="Delete document"
        destructive
        onConfirm={async () => {
          if (!deleteTarget) return;
          try {
            await remove.mutateAsync(deleteTarget.id);
            toast({ title: "Document deleted", variant: "success" });
          } catch (err) {
            mutationError(err);
            throw err;
          }
        }}
      />

      <ConfirmDialog
        open={bulkDeleteOpen}
        onOpenChange={setBulkDeleteOpen}
        title={`Delete ${selected.size} document${selected.size === 1 ? "" : "s"}?`}
        description="The files and their indexed chunks will be removed. This cannot be undone."
        confirmLabel="Delete selected"
        destructive
        onConfirm={async () => {
          const ids = [...selected];
          let failed = 0;
          for (const id of ids) {
            try {
              await remove.mutateAsync(id);
            } catch {
              failed += 1;
            }
          }
          setSelected(new Set());
          if (failed) {
            toast({
              title: `${failed} of ${ids.length} documents could not be deleted`,
              variant: "destructive",
            });
            throw new Error("bulk delete partially failed");
          }
          toast({
            title: `Deleted ${ids.length} document${ids.length === 1 ? "" : "s"}`,
            variant: "success",
          });
        }}
      />
    </>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

function DocumentsPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const workspaceId = searchParams.get("workspace") ?? "";
  const folderId = searchParams.get("folder");

  const folders = useFolders(workspaceId);
  const path = useMemo(
    () => folderPath(folders.data ?? [], folderId),
    [folders.data, folderId],
  );

  const selectFolder = (id: string | null) =>
    router.replace(`/documents?workspace=${workspaceId}${id ? `&folder=${id}` : ""}`);

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="Documents"
          description="Your source library — parsed, chunked and indexed for grounded research."
        >
          <WorkspacePicker
            value={workspaceId || undefined}
            onChange={(id) => router.replace(`/documents?workspace=${id}`)}
            className="w-72"
          />
        </PageHeader>

        {workspaceId ? (
          <div className="flex flex-col gap-6 lg:flex-row">
            <FolderSidebar
              workspaceId={workspaceId}
              activeFolderId={folderId}
              onSelect={selectFolder}
              className="lg:w-64 lg:border-r lg:pr-4"
            />

            <div className="min-w-0 flex-1 space-y-4">
              <nav
                aria-label="Current folder"
                className="flex flex-wrap items-center gap-1 text-sm text-muted-foreground"
              >
                <button
                  type="button"
                  onClick={() => selectFolder(null)}
                  className={cn(
                    "hover:text-foreground",
                    path.length === 0 && "font-medium text-foreground",
                  )}
                >
                  My documents
                </button>
                {path.map((f, i) => (
                  <span key={f.id} className="flex items-center gap-1">
                    <ChevronRight className="h-3.5 w-3.5" />
                    <button
                      type="button"
                      onClick={() => selectFolder(f.id)}
                      className={cn(
                        "hover:text-foreground",
                        i === path.length - 1 && "font-medium text-foreground",
                      )}
                    >
                      {f.name}
                    </button>
                  </span>
                ))}
              </nav>

              <DocumentsLibrary workspaceId={workspaceId} folderId={folderId} />
            </div>
          </div>
        ) : (
          <EmptyState
            icon={Files}
            title="Select a workspace"
            description="Choose a workspace above to see and upload its documents."
          />
        )}
      </div>
    </AppShell>
  );
}

export default function DocumentsPage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-4 p-8">
          <Skeleton className="h-9 w-48" />
          <Skeleton className="h-40 w-full" />
        </div>
      }
    >
      <DocumentsPageInner />
    </Suspense>
  );
}
