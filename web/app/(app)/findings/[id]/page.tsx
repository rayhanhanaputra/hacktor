import { Suspense } from "react";
import FindingView from "@/components/FindingView";

export default function FindingPage() {
  return (
    <Suspense fallback={<div className="card">Loading finding…</div>}>
      <FindingView />
    </Suspense>
  );
}
