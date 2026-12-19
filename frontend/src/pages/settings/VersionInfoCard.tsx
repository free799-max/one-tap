import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  CheckCircle2,
  ChevronRight,
  CircleAlert,
  Download,
  History,
  Package,
  RefreshCw,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useAuth } from "@/hooks/useAuth";
import {
  useAppVersionInfo,
  useOneTapAutoUpdate,
  useSelfUpdateStatus,
  useUpdateOneTapAutoUpdate,
} from "@/hooks/useSettings";
import { isSelfUpdateActive } from "@/lib/self-update";
import { formatDate, formatVersion } from "@/lib/utils";
import { ReleaseHistoryDialog } from "./ReleaseHistoryDialog";
import { SelfUpdateDialog } from "./SelfUpdateDialog";

export function VersionInfoCard() {
  const { data, isLoading, isFetching, refetch } = useAppVersionInfo();
  const { data: updateJob } = useSelfUpdateStatus();
  const { data: autoUpdate } = useOneTapAutoUpdate();
  const updateAutoUpdate = useUpdateOneTapAutoUpdate();
  const { user } = useAuth();
  const [historyOpen, setHistoryOpen] = useState(false);
  const [updateOpen, setUpdateOpen] = useState(false);
  const release = data?.latest_release;
  const updating = isSelfUpdateActive(updateJob);
  const isAdmin = user?.role === "admin";

  return (
    <Card className="rounded-xl">
      <CardHeader className="border-b">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <CardTitle className="flex items-center gap-2 text-base">
            <Package className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
            OneTap 版本
          </CardTitle>
          {isAdmin && autoUpdate && (
            <div className="flex flex-1 flex-wrap items-center gap-2">
              <Switch
                id="onetap_auto_update"
                checked={autoUpdate.enabled}
                disabled={updateAutoUpdate.isPending || updating}
                onCheckedChange={(enabled) => updateAutoUpdate.mutate(enabled)}
              />
              <Label htmlFor="onetap_auto_update" className="text-xs font-medium">
                自动更新 OneTap
              </Label>
              <span className="text-xs text-muted-foreground">
                仅稳定版 · {String(autoUpdate.window_start).padStart(2, "0")}:00–
                {String(autoUpdate.window_end).padStart(2, "0")}:00
              </span>
            </div>
          )}
          <div className="flex items-center gap-2">
            {isAdmin && (updating || (data?.update_available && release)) && (
              <Button
                type="button"
                size="sm"
                onClick={() => setUpdateOpen(true)}
              >
                {updating ? <RefreshCw className="animate-spin" /> : <Download />}
                {updating ? "更新进度" : "立即更新"}
              </Button>
            )}
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => void refetch()}
              disabled={isFetching || updating}
              aria-label="检查最新版本"
            >
              <RefreshCw
                className={isFetching ? "animate-spin" : undefined}
                aria-hidden="true"
              />
              {isFetching ? "检查中..." : "检查更新"}
            </Button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {isLoading || !data ? (
          <div className="text-sm text-muted-foreground">正在读取版本信息...</div>
        ) : (
          <>
            <div className="flex w-full flex-wrap items-center justify-between gap-x-8 gap-y-3">
              <div className="flex items-center gap-2">
                <span className="text-xs text-muted-foreground">当前版本</span>
                <span className="font-mono text-sm font-medium">
                  {formatVersion(data.current_version)}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-muted-foreground">最新正式版</span>
                <span className="font-mono text-sm font-medium">
                  {release ? formatVersion(release.version) : "暂未获取"}
                </span>
                {release &&
                  (data.update_available ? (
                    <Badge className="rounded-md">发现新版本</Badge>
                  ) : (
                    <Badge variant="secondary" className="rounded-md">
                      <CheckCircle2 aria-hidden="true" />
                      已是最新
                    </Badge>
                  ))}
              </div>
              {release?.published_at && (
                <span className="text-xs text-muted-foreground">
                  发布于 {formatDate(release.published_at)}
                </span>
              )}
              {release && (
                <Button
                  type="button"
                  variant="link"
                  size="sm"
                  className="h-auto px-0 text-xs"
                  onClick={() => setHistoryOpen(true)}
                >
                  <History aria-hidden="true" />
                  查看发布记录
                </Button>
              )}
            </div>

            {release?.changelog && (
              <details className="group">
                <summary className="flex w-fit cursor-pointer items-center gap-1.5 rounded-md px-1 py-1 text-xs font-medium text-foreground transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
                  <ChevronRight
                    className="h-3.5 w-3.5 text-muted-foreground transition-transform group-open:rotate-90"
                    aria-hidden="true"
                  />
                  {data.update_available ? "查看本次更新内容" : "查看当前版本更新内容"}
                </summary>
                <div className="markdown-body mt-2 rounded-lg bg-muted/40 px-3 py-2 text-xs">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>
                    {release.changelog}
                  </ReactMarkdown>
                </div>
              </details>
            )}

            {data.update_check_error && (
              <div className="flex items-start gap-2 text-xs text-muted-foreground">
                <CircleAlert
                  className="mt-0.5 h-3.5 w-3.5 shrink-0"
                  aria-hidden="true"
                />
                <span>暂时无法获取最新版本：{data.update_check_error}</span>
              </div>
            )}
          </>
        )}
      </CardContent>
      <ReleaseHistoryDialog
        open={historyOpen}
        onOpenChange={setHistoryOpen}
        latestVersion={release?.version}
      />
      {data && release && (
        <SelfUpdateDialog
          open={updateOpen}
          onOpenChange={setUpdateOpen}
          currentVersion={data.current_version}
          release={release}
        />
      )}
    </Card>
  );
}
