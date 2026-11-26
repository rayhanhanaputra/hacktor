import { Suspense } from "react";
import RunView from "@/components/RunView";

export default function RunPage() {
  return (
    <Suspense fallback={<div className="card">Loading run…</div>}>
      <RunView />
    </Suspense>
  );
}
