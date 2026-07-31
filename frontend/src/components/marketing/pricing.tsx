"use client";

import Link from "next/link";
import { motion } from "framer-motion";
import { Check } from "lucide-react";

import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { SiteNav } from "@/components/marketing/site-nav";
import { SiteFooter } from "@/components/marketing/site-footer";

/**
 * Marketing tiers — mirror the Basic / Standard / Professional plans served by
 * GET /billing/plans (quotas are enforced server-side; these are the
 * public-facing descriptions of the same three plans).
 */
const tiers = [
  {
    name: "Basic",
    price: "$0",
    period: "forever",
    description: "Evaluate the platform with your own documents.",
    cta: "Start for free",
    href: "/register",
    highlighted: false,
    features: [
      "1 workspace, 1 seat",
      "25 documents, 250 MB storage",
      "10 research runs per month",
      "Cited chat and report exports",
      "Verbatim citation verification",
    ],
  },
  {
    name: "Standard",
    price: "$29",
    period: "per seat / month",
    description: "For teams running research every week.",
    cta: "Start 14-day trial",
    href: "/register",
    highlighted: true,
    features: [
      "Unlimited workspaces, up to 10 seats",
      "500 documents, 25 GB storage",
      "200 research runs per month",
      "Priority ingestion and reranking",
      "Human-in-the-loop review workflows",
      "API keys for programmatic access",
    ],
  },
  {
    name: "Professional",
    price: "Custom",
    period: "annual agreement",
    description: "For organizations with compliance needs.",
    cta: "Contact sales",
    href: "/register",
    highlighted: false,
    features: [
      "Unlimited seats and storage",
      "Custom research and token quotas",
      "SSO, audit logs, and admin controls",
      "Dedicated LLM provider configuration",
      "Uptime SLA and priority support",
    ],
  },
];

export function PricingPage() {
  return (
    <div className="flex min-h-screen flex-col">
      <SiteNav />
      <section className="py-24">
        <div className="container">
          <motion.div
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5 }}
            className="mx-auto mb-16 max-w-2xl text-center"
          >
            <h1 className="text-4xl font-bold tracking-tight md:text-5xl">
              Pricing that scales with your research
            </h1>
            <p className="mt-4 text-lg text-muted-foreground">
              Every plan includes parallel research agents, deterministic citation verification,
              and human review. Upgrade when your corpus and your team grow.
            </p>
          </motion.div>

          <div className="grid gap-6 lg:grid-cols-3">
            {tiers.map((tier, i) => (
              <motion.div
                key={tier.name}
                initial={{ opacity: 0, y: 24 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.5, delay: i * 0.08 }}
              >
                <Card
                  className={cn(
                    "flex h-full flex-col",
                    tier.highlighted && "border-primary shadow-lg ring-1 ring-primary",
                  )}
                >
                  <CardHeader>
                    <div className="flex items-center justify-between">
                      <CardTitle className="text-xl">{tier.name}</CardTitle>
                      {tier.highlighted && <Badge>Most popular</Badge>}
                    </div>
                    <CardDescription>{tier.description}</CardDescription>
                    <div className="pt-4">
                      <span className="text-4xl font-bold tracking-tight">{tier.price}</span>
                      <span className="ml-2 text-sm text-muted-foreground">{tier.period}</span>
                    </div>
                  </CardHeader>
                  <CardContent className="flex flex-1 flex-col gap-6">
                    <ul className="flex-1 space-y-3 text-sm">
                      {tier.features.map((feature) => (
                        <li key={feature} className="flex items-start gap-2">
                          <Check className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                          <span>{feature}</span>
                        </li>
                      ))}
                    </ul>
                    <Button
                      variant={tier.highlighted ? "default" : "outline"}
                      size="lg"
                      asChild
                    >
                      <Link href={tier.href}>{tier.cta}</Link>
                    </Button>
                  </CardContent>
                </Card>
              </motion.div>
            ))}
          </div>

          <motion.p
            initial={{ opacity: 0 }}
            whileInView={{ opacity: 1 }}
            viewport={{ once: true }}
            transition={{ duration: 0.5, delay: 0.2 }}
            className="mx-auto mt-12 max-w-xl text-center text-sm text-muted-foreground"
          >
            Quotas for documents, storage, research runs, tokens, and seats are enforced per
            billing period and visible at any time on your dashboard. Change or cancel your plan
            whenever you need to.
          </motion.p>
        </div>
      </section>
      <SiteFooter />
    </div>
  );
}
