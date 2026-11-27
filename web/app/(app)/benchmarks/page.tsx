import type { Metadata } from "next";
import { Suspense } from "react";
import BenchList from "@/components/BenchView";

export const metadata: Metadata = { title: "Benchmarks" };

export default function BenchmarksPage() {
  return (
    <Suspense fallback={null}>
      <BenchList />
    </Suspense>
  );
}
