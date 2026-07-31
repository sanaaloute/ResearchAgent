import Link from "next/link";
import { BarChart3 } from "lucide-react";

const columns = [
  {
    title: "Product",
    links: [
      { label: "Features", href: "/#features" },
      { label: "How it works", href: "/#how-it-works" },
      { label: "Pricing", href: "/pricing" },
    ],
  },
  {
    title: "Platform",
    links: [
      { label: "Sign in", href: "/login" },
      { label: "Create account", href: "/register" },
      { label: "Dashboard", href: "/dashboard" },
    ],
  },
];

export function SiteFooter() {
  return (
    <footer className="border-t bg-card">
      <div className="container grid gap-8 py-12 md:grid-cols-4">
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary text-primary-foreground">
              <BarChart3 className="h-4 w-4" />
            </span>
            <span className="text-lg font-semibold tracking-tight">DeepResearch</span>
          </div>
          <p className="max-w-xs text-sm text-muted-foreground">
            Multi-agent research over your documents — every claim verified, every excerpt cited.
          </p>
        </div>
        {columns.map((col) => (
          <div key={col.title} className="space-y-3">
            <p className="text-sm font-semibold">{col.title}</p>
            <ul className="space-y-2 text-sm text-muted-foreground">
              {col.links.map((link) => (
                <li key={link.label}>
                  <Link href={link.href} className="transition-colors hover:text-foreground">
                    {link.label}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        ))}
        <div className="space-y-3">
          <p className="text-sm font-semibold">Trust</p>
          <ul className="space-y-2 text-sm text-muted-foreground">
            <li>Verbatim citations, verified by code</li>
            <li>Human-in-the-loop review</li>
            <li>Workspace-level access control</li>
          </ul>
        </div>
      </div>
      <div className="border-t">
        <div className="container flex h-14 items-center justify-between text-xs text-muted-foreground">
          <span>© {new Date().getFullYear()} DeepResearch. All rights reserved.</span>
          <span>Built for teams that cite their sources.</span>
        </div>
      </div>
    </footer>
  );
}
