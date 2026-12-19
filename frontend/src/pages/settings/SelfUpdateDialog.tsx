import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Loader2 } from "lucide-react";
import type { AppReleaseInfo } from "@/api/settings";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Progress } from "@/components/ui/progress";
import { useSelfUpdateStatus, useStartSelfUpdate } from "@/hooks/useSettings";
import { isSelfUpdateActive } from "@/lib/self-update";
import { formatVersion } from "@/lib/utils";

const STATUS_LABELS: Record<string, string> = {
  queued: "等待启动更新器",
  pulling: "正在拉取目标镜像",
  backup: "正在备份数据库",
  recreating: "正在重建 OneTap 容器",
  health_check: "正在检查新版本健康状态",
  rolling_back: "正在回滚到原版本",
  succeeded: "更新完成",
  failed: "更新失败",
  rolled_back: "更新失败，已回滚",
};

const STATUS_PROGRESS: Record<string, number> = {
  queued: 8,
  pulling: 25,
  backup: 45,
  recreating: 65,
  health_check: 85,
  rolling_back: 85,
  succeeded: 100,
  failed: 100,
  rolled_back: 100,
};

interface SelfUpdateDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  currentVersion: string;
  release: AppReleaseInfo;
}

export function SelfUpdateDialog({
  open,
  onOpenChange,
  currentVersion,
  release,
}: SelfUpdateDialogProps) {
  const { data: job } = useSelfUpdateStatus();
  const start = useStartSelfUpdate();
  const queryClient = useQueryClient();
  const [started, setStarted] = useState(false);

  useEffect(() => {
    if (!open) setStarted(false);
  }, [open]);

  useEffect(() => {
    if (started && job?.status === "succeeded") {
      void queryClient.invalidateQueries({ queryKey: ["settings", "app-version"] });
    }
  }, [job?.status, queryClient, started]);

  const active = isSelfUpdateActive(job);
  const showJob = Boolean(job && (active || started));

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>{showJob ? "OneTap 更新进度" : "确认更新 OneTap？"}</DialogTitle>
          <DialogDescription>
            {showJob && job
              ? `${formatVersion(job.current_version)} → ${formatVersion(job.target_version)}`
              : `${formatVersion(currentVersion)} → ${formatVersion(release.version)}`}
          </DialogDescription>
        </DialogHeader>

        {showJob && job ? (
          <div className="space-y-4">
            <div className="flex items-center gap-2 text-sm font-medium">
              {active ? (
                <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
              ) : job.status === "succeeded" ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden="true" />
              ) : null}
              {STATUS_LABELS[job.status] ?? job.status}
              <Badge className="rounded-md" variant="secondary">
                {job.mode === "auto" ? "自动更新" : "手动更新"}
              </Badge>
            </div>
            <Progress value={STATUS_PROGRESS[job.status] ?? 0} />
            {active && (
              <p className="text-xs leading-relaxed text-muted-foreground">
                重建期间页面可能暂时无法访问。服务恢复后会自动继续显示进度，请勿关闭宿主机 Docker。
              </p>
            )}
            {job.status === "succeeded" && (
              <p className="text-sm text-emerald-700 dark:text-emerald-400">
                新版本已启动并通过健康检查。
              </p>
            )}
            {job.error && (
              <div role="alert" className="rounded-lg bg-destructive/10 px-3 py-2 text-xs leading-relaxed text-destructive">
                {job.error}
              </div>
            )}
          </div>
        ) : (
          <div className="space-y-4">
            <p className="text-sm leading-relaxed text-muted-foreground">
              更新前会备份数据库，随后重建 OneTap 容器。重建期间会有短暂服务中断；健康检查失败时会自动回滚。
            </p>
            {release.changelog && (
              <div className="markdown-body max-h-64 overflow-y-auto rounded-lg bg-muted/40 px-3 py-2 text-xs">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>
                  {release.changelog}
                </ReactMarkdown>
              </div>
            )}
          </div>
        )}

        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            {active ? "关闭，后台继续" : showJob ? "关闭" : "取消"}
          </Button>
          {!showJob && (
            <Button
              type="button"
              disabled={start.isPending}
              onClick={() =>
                start.mutate(release.version, {
                  onSuccess: () => setStarted(true),
                })
              }
            >
              {start.isPending && <Loader2 className="animate-spin" aria-hidden="true" />}
              {start.isPending ? "正在启动..." : "确认更新"}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
