import type { Metadata } from "next";

import { LandingPage } from "@/components/marketing/landing";

export const metadata: Metadata = {
  title: "DeepResearch — AI research grounded in your documents",
};

export default function Home() {
  return <LandingPage />;
}
