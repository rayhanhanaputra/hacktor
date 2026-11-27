import { Suspense } from "react";
import { BenchDetail } from "@/components/BenchView";

export default function BenchmarkPage() {
  return (
    <Suspense fallback={<div className="card">Loading benchmark…</div>}>
      <BenchDetail />
    </Suspense>
  );
}
