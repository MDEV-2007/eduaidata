import type { ReactNode } from "react";
import { FilterBar } from "@/components/analytics-chrome";

export default function AnalyticsLayout({ children }: { children: ReactNode }) {
  return (
    <div className="mx-auto max-w-7xl space-y-5">
      <FilterBar />
      {children}
    </div>
  );
}
