import { BarChart3, Quote, ShieldCheck, Workflow } from "lucide-react";

/**
 * Left panel of the split-screen auth layout: brand story + product proof points.
 */
export function AuthSidePanel() {
  const points = [
    {
      icon: Workflow,
      title: "Parallel research agents",
      text: "Your question is decomposed, investigated in parallel, and merged into one evidence pool.",
    },
    {
      icon: Quote,
      title: "Verbatim citations",
      text: "Excerpts are copied and verified by deterministic code — never invented by a model.",
    },
    {
      icon: ShieldCheck,
      title: "Human review built in",
      text: "Drafts pause for approval, and rejected reports are revised with your feedback.",
    },
  ];

  return (
    <div className="relative hidden flex-col justify-between overflow-hidden bg-primary p-12 text-primary-foreground lg:flex">
      <div className="bg-grid absolute inset-0 opacity-20 [mask-image:radial-gradient(ellipse_at_top_left,black,transparent_70%)]" />
      <div className="relative flex items-center gap-2">
        <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-white/15">
          <BarChart3 className="h-5 w-5" />
        </span>
        <span className="text-lg font-semibold tracking-tight">DeepResearch</span>
      </div>
      <div className="relative space-y-8">
        <h2 className="max-w-md text-3xl font-bold leading-tight">
          Answers your whole team can audit, line by line.
        </h2>
        <ul className="space-y-6">
          {points.map((point) => (
            <li key={point.title} className="flex gap-4">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-white/15">
                <point.icon className="h-5 w-5" />
              </span>
              <div>
                <p className="font-semibold">{point.title}</p>
                <p className="text-sm text-primary-foreground/80">{point.text}</p>
              </div>
            </li>
          ))}
        </ul>
      </div>
      <p className="relative text-sm text-primary-foreground/70">
        Trusted by research, legal, and strategy teams who cite their sources.
      </p>
    </div>
  );
}
