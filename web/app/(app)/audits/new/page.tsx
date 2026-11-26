import type { Metadata } from "next";
import { Suspense } from "react";
import NewRun from "@/components/NewRun";

export const metadata: Metadata = { title: "New audit" };

export default function NewAuditPage() {
  return (
    <Suspense fallback={null}>
      <NewRun />
    </Suspense>
  );
}
