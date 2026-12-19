import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useAppReleaseHistory } from "@/hooks/useSettings";
import { formatDate, formatVersion } from "@/lib/utils";

interface ReleaseHistoryDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  latestVersion?: string;
}

export function ReleaseHistoryDialog({
  open,
  onOpenChange,
  latestVersion,
}: ReleaseHistoryDialogProps) {
  const { data, isLoading } = useAppReleaseHistory(open);
  const releases = data?.releases ?? [];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>历史版本</DialogTitle>
          <DialogDescription>
            OneTap 已发布的稳定版本及对应更新内容。
          </DialogDescription>
        </DialogHeader>

        {isLoading ? (
          <div className="py-8 text-center text-sm text-muted-foreground">
            正在读取历史版本...
          </div>
        ) : data?.update_check_error ? (
          <div role="alert" className="text-sm text-destructive">
            暂时无法获取历史版本：{data.update_check_error}
          </div>
        ) : releases.length === 0 ? (
          <div className="py-8 text-center text-sm text-muted-foreground">
            暂无历史版本记录
          </div>
        ) : (
          <div className="max-h-[65vh] space-y-3 overflow-y-auto pr-1">
            {releases.map((release) => (
              <article
                key={release.version}
                className="rounded-lg border border-border/60 px-4 py-3"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-sm font-semibold">
                    {formatVersion(release.version)}
                  </span>
                  {release.version === latestVersion && (
                    <Badge variant="secondary" className="rounded-md">
                      最新正式版
                    </Badge>
                  )}
                  <span className="ml-auto text-xs text-muted-foreground">
                    {release.published_at
                      ? formatDate(release.published_at)
                      : "发布时间未知"}
                  </span>
                </div>
                {release.changelog && (
                  <div className="markdown-body mt-3 text-xs">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>
                      {release.changelog}
                    </ReactMarkdown>
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
