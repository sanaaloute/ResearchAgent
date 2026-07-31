"use client";

import Link from "next/link";
import { motion } from "framer-motion";
import {
  ArrowRight,
  FileSearch,
  GitBranch,
  Quote,
  ShieldCheck,
  Sparkles,
  UserCheck,
  Workflow,
  MessagesSquare,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { SiteNav } from "@/components/marketing/site-nav";
import { SiteFooter } from "@/components/marketing/site-footer";

const fadeUp = {
  initial: { opacity: 0, y: 24 },
  whileInView: { opacity: 1, y: 0 },
  viewport: { once: true, margin: "-80px" },
  transition: { duration: 0.5 },
};

const features = [
  {
    icon: FileSearch,
    title: "Your corpus, fully indexed",
    description:
      "Upload PDFs, contracts, and reports. Heading-aware chunking keeps every paragraph addressable, so answers point to exact sections — not vague document names.",
  },
  {
    icon: GitBranch,
    title: "Parallel research agents",
    description:
      "One question fans out into focused sub-investigations that run concurrently, then merge into a single deduplicated evidence pool.",
  },
  {
    icon: Quote,
    title: "Citations that cannot be fabricated",
    description:
      "Agents select evidence by ID; deterministic code copies the verbatim excerpt and verifies it character-by-character against the source document.",
  },
  {
    icon: ShieldCheck,
    title: "Conflicts surfaced, not smoothed over",
    description:
      "When two sources disagree, DeepResearch reports the disagreement with both sides cited — and applies document precedence rules when they exist.",
  },
  {
    icon: UserCheck,
    title: "Human-in-the-loop review",
    description:
      "Drafts pause for your approval. Reject with feedback and the report is revised — never silently shipped.",
  },
  {
    icon: MessagesSquare,
    title: "Cited chat over your workspace",
    description:
      "Ask follow-up questions in conversation. Every answer streams token-by-token with its citations attached.",
  },
];

const steps = [
  {
    icon: Sparkles,
    step: "01",
    title: "Connect your documents",
    description:
      "Create a workspace, invite your team, and drop in the source material. Ingestion is asynchronous — large files parse in the background while you keep working.",
  },
  {
    icon: Workflow,
    step: "02",
    title: "Ask the hard question",
    description:
      "A planning agent decomposes your question into parallel research tasks. Hybrid search — BM25 plus vector retrieval with reranking — pulls the strongest evidence.",
  },
  {
    icon: ShieldCheck,
    step: "03",
    title: "Review the verified draft",
    description:
      "Every excerpt is deterministically verified against the original file. A quality gate checks coverage, then the draft waits for your decision.",
  },
  {
    icon: FileSearch,
    step: "04",
    title: "Export and share",
    description:
      "Approve and export the final report as Markdown, HTML, PDF, or DOCX — complete with a full execution trace for audit.",
  },
];

export function LandingPage() {
  return (
    <div className="flex min-h-screen flex-col">
      <SiteNav />

      {/* Hero */}
      <section className="relative overflow-hidden">
        <div className="bg-grid absolute inset-0 [mask-image:radial-gradient(ellipse_at_center,black_30%,transparent_75%)]" />
        <div className="container relative flex flex-col items-center gap-8 py-28 text-center md:py-36">
          <motion.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5 }}
            className="inline-flex items-center gap-2 rounded-full border bg-card px-4 py-1.5 text-sm text-muted-foreground"
          >
            <Sparkles className="h-4 w-4 text-primary" />
            Multi-agent research, engineered for evidence
          </motion.div>
          <motion.h1
            initial={{ opacity: 0, y: 24 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.55, delay: 0.08 }}
            className="max-w-4xl text-4xl font-bold tracking-tight md:text-6xl"
          >
            Research reports where <span className="text-gradient">every sentence</span> has a
            source
          </motion.h1>
          <motion.p
            initial={{ opacity: 0, y: 24 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.55, delay: 0.16 }}
            className="max-w-2xl text-lg text-muted-foreground md:text-xl"
          >
            DeepResearch reads your documents with a team of specialized agents, cross-examines
            what they find, and writes reports backed by verbatim, machine-verified citations.
          </motion.p>
          <motion.div
            initial={{ opacity: 0, y: 24 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.55, delay: 0.24 }}
            className="flex flex-col gap-3 sm:flex-row"
          >
            <Button size="lg" asChild>
              <Link href="/register">
                Start researching free <ArrowRight />
              </Link>
            </Button>
            <Button size="lg" variant="outline" asChild>
              <Link href="/pricing">View pricing</Link>
            </Button>
          </motion.div>
        </div>
      </section>

      {/* Features */}
      <section id="features" className="border-t bg-card/50 py-24">
        <div className="container">
          <motion.div {...fadeUp} className="mx-auto mb-14 max-w-2xl text-center">
            <h2 className="text-3xl font-bold tracking-tight md:text-4xl">
              Built for questions that matter
            </h2>
            <p className="mt-4 text-lg text-muted-foreground">
              Summaries are easy. Trustworthy answers are not. Every layer of DeepResearch exists
              to keep the evidence chain intact.
            </p>
          </motion.div>
          <div className="grid gap-6 md:grid-cols-2 lg:grid-cols-3">
            {features.map((feature, i) => (
              <motion.div
                key={feature.title}
                {...fadeUp}
                transition={{ duration: 0.5, delay: i * 0.06 }}
              >
                <Card className="h-full">
                  <CardHeader>
                    <span className="mb-2 flex h-10 w-10 items-center justify-center rounded-lg bg-accent text-accent-foreground">
                      <feature.icon className="h-5 w-5" />
                    </span>
                    <CardTitle className="text-lg">{feature.title}</CardTitle>
                  </CardHeader>
                  <CardContent className="text-sm text-muted-foreground">
                    {feature.description}
                  </CardContent>
                </Card>
              </motion.div>
            ))}
          </div>
        </div>
      </section>

      {/* How it works */}
      <section id="how-it-works" className="py-24">
        <div className="container">
          <motion.div {...fadeUp} className="mx-auto mb-14 max-w-2xl text-center">
            <h2 className="text-3xl font-bold tracking-tight md:text-4xl">How it works</h2>
            <p className="mt-4 text-lg text-muted-foreground">
              From raw documents to a reviewed, exportable report in four steps.
            </p>
          </motion.div>
          <div className="grid gap-8 md:grid-cols-2 lg:grid-cols-4">
            {steps.map((step, i) => (
              <motion.div
                key={step.step}
                {...fadeUp}
                transition={{ duration: 0.5, delay: i * 0.08 }}
                className="relative"
              >
                <span className="text-5xl font-bold text-accent">{step.step}</span>
                <div className="mt-4 flex items-center gap-2">
                  <step.icon className="h-5 w-5 text-primary" />
                  <h3 className="text-lg font-semibold">{step.title}</h3>
                </div>
                <p className="mt-2 text-sm text-muted-foreground">{step.description}</p>
              </motion.div>
            ))}
          </div>
        </div>
      </section>

      {/* CTA */}
      <section className="border-t bg-card/50 py-24">
        <motion.div {...fadeUp} className="container flex flex-col items-center gap-6 text-center">
          <h2 className="max-w-2xl text-3xl font-bold tracking-tight md:text-4xl">
            Stop trusting answers you cannot audit
          </h2>
          <p className="max-w-xl text-lg text-muted-foreground">
            Create a workspace, upload your sources, and get your first cited report in minutes.
            The Basic plan includes everything you need to evaluate the platform.
          </p>
          <Button size="lg" asChild>
            <Link href="/register">
              Create your workspace <ArrowRight />
            </Link>
          </Button>
        </motion.div>
      </section>

      <SiteFooter />
    </div>
  );
}
