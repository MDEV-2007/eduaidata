import { Badge } from "@/components/ui";
import type { JobStatus } from "@/lib/types";

const TONE = {
  pending: "neutral",
  processing: "neutral",
  completed: "success",
  partially_completed: "warning",
  failed: "danger",
  cancelled: "neutral",
} as const;

export function JobStatusBadge({ status }: { status: JobStatus }) {
  return <Badge tone={TONE[status]}>{status.replace("_", " ")}</Badge>;
}
