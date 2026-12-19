import type { SelfUpdateJob } from "@/api/settings";

const ACTIVE_STATUSES = [
  "queued",
  "pulling",
  "backup",
  "recreating",
  "health_check",
  "rolling_back",
];

export function isSelfUpdateActive(job?: SelfUpdateJob | null): boolean {
  return Boolean(job && ACTIVE_STATUSES.includes(job.status));
}
