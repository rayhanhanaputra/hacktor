import { Suspense } from "react";
import OverviewView from "@/components/OverviewView";

export default function HomePage() {
  return (
    <Suspense fallback={null}>
      <OverviewView />
    </Suspense>
  );
}
