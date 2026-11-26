import { Suspense } from "react";
import Sidebar from "@/components/Sidebar";

export default function AppLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <div className="app">
      <Suspense fallback={<aside className="side" />}>
        <Sidebar />
      </Suspense>
      <main className="main">
        <div className="page">{children}</div>
      </main>
    </div>
  );
}
