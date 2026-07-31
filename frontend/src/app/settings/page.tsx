"use client";

import { useEffect, useState } from "react";
import { useTheme } from "next-themes";
import { Check, Monitor, Moon, Sun } from "lucide-react";

import { useLLMSettings, useProviders, useUpdateLLMSettings } from "@/lib/hooks";
import { useAuth } from "@/lib/auth";
import { cn, formatDate } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { ErrorState } from "@/components/shared/error-state";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "@/components/ui/toast";

// ---------------------------------------------------------------------------
// Profile
// ---------------------------------------------------------------------------

function ProfileTab() {
  const { user } = useAuth();
  if (!user) return <Skeleton className="h-48 w-full" />;

  const initials = user.full_name
    .split(" ")
    .map((part) => part[0])
    .filter(Boolean)
    .slice(0, 2)
    .join("")
    .toUpperCase();

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Profile</CardTitle>
        <CardDescription>Your account details.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <div className="flex items-center gap-4">
          <Avatar className="h-14 w-14">
            <AvatarFallback className="bg-primary/10 text-lg text-primary">{initials}</AvatarFallback>
          </Avatar>
          <div>
            <p className="text-lg font-semibold">{user.full_name}</p>
            <p className="text-sm text-muted-foreground">{user.email}</p>
            <div className="mt-1 flex gap-2">
              {user.is_active ? (
                <Badge variant="success">Active</Badge>
              ) : (
                <Badge variant="destructive">Deactivated</Badge>
              )}
              {user.is_superadmin && <Badge variant="secondary">Superadmin</Badge>}
            </div>
          </div>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-2">
            <Label>Full name</Label>
            <Input value={user.full_name} readOnly disabled />
          </div>
          <div className="space-y-2">
            <Label>Email</Label>
            <Input value={user.email} readOnly disabled />
          </div>
          <div className="space-y-2">
            <Label>Member since</Label>
            <Input value={formatDate(user.created_at)} readOnly disabled />
          </div>
        </div>
        <p className="text-xs text-muted-foreground">
          Profile editing and password changes are not available yet — contact your administrator.
        </p>
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// LLM settings
// ---------------------------------------------------------------------------

function LLMTab() {
  const providers = useProviders();
  const settings = useLLMSettings();
  const update = useUpdateLLMSettings();

  const providerList = providers.data ?? [];

  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");

  useEffect(() => {
    if (settings.data) {
      setProvider(settings.data.provider ?? "");
      setModel(settings.data.model ?? "");
    }
  }, [settings.data]);

  if (settings.isLoading || providers.isLoading) {
    return (
      <Card>
        <CardHeader>
          <Skeleton className="h-5 w-32" />
        </CardHeader>
        <CardContent className="space-y-4">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
        </CardContent>
      </Card>
    );
  }

  if (settings.isError) {
    return (
      <ErrorState
        title="Could not load LLM settings"
        description={settings.error instanceof Error ? settings.error.message : undefined}
        onRetry={() => settings.refetch()}
        retrying={settings.isRefetching}
      />
    );
  }

  if (providers.isError) {
    return (
      <ErrorState
        title="Could not load providers"
        description={providers.error instanceof Error ? providers.error.message : undefined}
        onRetry={() => providers.refetch()}
        retrying={providers.isRefetching}
      />
    );
  }

  const selected = providerList.find((p) => p.id === provider);
  const models = selected?.models ?? [];

  const save = async () => {
    if (!provider) {
      toast({ title: "Provider is required", variant: "destructive" });
      return;
    }
    if (!model) {
      toast({ title: "Model is required", variant: "destructive" });
      return;
    }
    try {
      await update.mutateAsync({ provider, model });
      toast({ title: "LLM settings saved", variant: "success" });
    } catch (err) {
      toast({
        title: "Could not save settings",
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">LLM provider</CardTitle>
        <CardDescription>
          Choose which model powers research, chat and document capabilities.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {providerList.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No providers available on your plan.
          </p>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-2">
              <Label>Provider</Label>
              <Select
                value={provider}
                onValueChange={(v) => {
                  setProvider(v);
                  setModel("");
                }}
              >
                <SelectTrigger>
                  <SelectValue placeholder="Select a provider" />
                </SelectTrigger>
                <SelectContent>
                  {providerList.map((p) => (
                    <SelectItem key={p.id} value={p.id}>
                      {p.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label>Model</Label>
              <Select value={model} onValueChange={setModel} disabled={!selected}>
                <SelectTrigger>
                  <SelectValue placeholder={selected ? "Select a model" : "Select a provider first"} />
                </SelectTrigger>
                <SelectContent>
                  {models.map((m) => (
                    <SelectItem key={m.id} value={m.id}>
                      <span className="flex items-center gap-2">
                        {m.label}
                        <Badge variant="secondary">{m.tier}</Badge>
                      </span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
        )}

        <Button onClick={save} disabled={update.isPending || providerList.length === 0}>
          {update.isPending ? "Saving…" : "Save settings"}
        </Button>
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Appearance
// ---------------------------------------------------------------------------

function AppearanceTab() {
  const { theme, setTheme } = useTheme();
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  const options = [
    { value: "light", label: "Light", icon: Sun },
    { value: "dark", label: "Dark", icon: Moon },
    { value: "system", label: "System", icon: Monitor },
  ];

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Appearance</CardTitle>
        <CardDescription>Switch between light, dark and system themes.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <div className="flex flex-wrap gap-3">
          {options.map(({ value, label, icon: Icon }) => {
            const active = mounted && theme === value;
            return (
              <button
                key={value}
                type="button"
                onClick={() => setTheme(value)}
                className={cn(
                  "flex w-28 flex-col items-center gap-2 rounded-lg border-2 px-4 py-4 text-sm transition-colors",
                  active ? "border-primary bg-primary/5" : "border-border hover:border-primary/40",
                )}
              >
                <Icon className="h-5 w-5" />
                <span className="flex items-center gap-1.5 font-medium">
                  {label}
                  {active && <Check className="h-3.5 w-3.5 text-primary" />}
                </span>
              </button>
            );
          })}
        </div>
        <div className="space-y-2">
          <p className="text-xs font-medium text-muted-foreground">Theme tokens</p>
          <div className="flex gap-2">
            {(["bg-primary", "bg-secondary", "bg-muted", "bg-accent", "bg-card"] as const).map((token) => (
              <div key={token} className="flex flex-col items-center gap-1">
                <span className={cn("h-10 w-10 rounded-md border", token)} />
                <span className="text-[10px] text-muted-foreground">{token.replace("bg-", "")}</span>
              </div>
            ))}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------------------

export default function SettingsPage() {
  return (
    <AppShell>
      <div className="space-y-8">
        <PageHeader title="Settings" description="Account, model and appearance preferences." />
        <Tabs defaultValue="profile">
          <TabsList>
            <TabsTrigger value="profile">Profile</TabsTrigger>
            <TabsTrigger value="llm">LLM</TabsTrigger>
            <TabsTrigger value="appearance">Appearance</TabsTrigger>
          </TabsList>
          <TabsContent value="profile" className="mt-4">
            <ProfileTab />
          </TabsContent>
          <TabsContent value="llm" className="mt-4">
            <LLMTab />
          </TabsContent>
          <TabsContent value="appearance" className="mt-4">
            <AppearanceTab />
          </TabsContent>
        </Tabs>
      </div>
    </AppShell>
  );
}
