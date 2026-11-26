import type { Metadata } from "next";
import { Suspense } from "react";
import AuditsView from "@/components/AuditsView";

export const metadata: Metadata = { title: "Audits" };

export default function AuditsPage() {
  return (
    <Suspense fallback={null}>
      <AuditsView />
    </Suspense>
  );
}
