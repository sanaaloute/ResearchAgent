"use client";

import { motion } from "framer-motion";

/**
 * Consistent page heading for app pages, with a subtle mount animation
 * matching the marketing pages.
 */
export function PageHeader({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  /** Action buttons rendered on the right. */
  children?: React.ReactNode;
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
      className="flex flex-wrap items-center justify-between gap-4"
    >
      <div className="space-y-1">
        <h1 className="text-2xl font-bold tracking-tight">{title}</h1>
        {description && <p className="text-sm text-muted-foreground">{description}</p>}
      </div>
      {children && <div className="flex items-center gap-2">{children}</div>}
    </motion.div>
  );
}
