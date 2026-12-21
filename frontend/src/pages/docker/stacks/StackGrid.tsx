/**
 * Compose 项目卡片网格（重构版）
 *
 * 头部工具栏包含标题/数量、搜索、全选、批量启停、刷新与创建。
 * 卡片按响应式网格排列。
 */

import { useMemo, useState } from "react";
import {
  Layers,
  ListChecks,
  Play,
  Plus,
  RefreshCw,
  Search,
  Square,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent } from "@/components/ui/card";
import { StackCard } from "./StackCard";
import { StackSelectionCheckbox } from "./StackSelectionCheckbox";
import { useContainers } from "@/hooks/useDocker";
import type { ComposeProject } from "@/hooks/useCompose";

const COMPOSE_PROJECT_LABEL = "com.docker.compose.project";

interface StackGridProps {
  projects: ComposeProject[];
  isLoading?: boolean;
  isRefetching?: boolean;
  onCreate: () => void;
  onRefetch?: () => void;
  onViewDetail: (project: ComposeProject) => void;
  onViewLogs: (project: ComposeProject) => void;
  onViewVersions: (project: ComposeProject) => void;
  onEdit: (project: ComposeProject) => void;
  onDelete: (project: ComposeProject) => void;
  onAction: (project: ComposeProject, action: "up" | "down" | "restart") => void;
  pendingProjectId: number | null;
  selectedProjectIds: Set<number>;
  onSelectedProjectIdsChange: (projectIds: Set<number>) => void;
  onBatchStart: () => void;
  onBatchStop: () => void;
  isBatchActionPending: boolean;
}

export function StackGrid({
  projects,
  isLoading,
  isRefetching,
  onCreate,
  onRefetch,
  onViewDetail,
  onViewLogs,
  onViewVersions,
  onEdit,
  onDelete,
  onAction,
  pendingProjectId,
  selectedProjectIds,
  onSelectedProjectIdsChange,
  onBatchStart,
  onBatchStop,
  isBatchActionPending,
}: StackGridProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [selectionMode, setSelectionMode] = useState(false);
  const { data: allContainers = [] } = useContainers();

  const containersByProject = useMemo(() => {
    const map = new Map<string, typeof allContainers>();
    for (const c of allContainers) {
      const projectName = c.labels?.[COMPOSE_PROJECT_LABEL];
      if (!projectName) continue;
      if (!map.has(projectName)) {
        map.set(projectName, []);
      }
      map.get(projectName)!.push(c);
    }
    return map;
  }, [allContainers]);

  const filteredProjects = useMemo(() => {
    if (!searchQuery.trim()) return projects;
    const q = searchQuery.trim().toLowerCase();
    return projects.filter(
      (p) =>
        p.project_name.toLowerCase().includes(q) ||
        (p.description?.toLowerCase().includes(q) ?? false)
    );
  }, [projects, searchQuery]);

  const selectableFilteredProjects = filteredProjects.filter(
    (project) => project.compose_available
  );
  const allFilteredSelected =
    selectableFilteredProjects.length > 0 &&
    selectableFilteredProjects.every((project) => selectedProjectIds.has(project.id));
  const someFilteredSelected = selectableFilteredProjects.some((project) =>
    selectedProjectIds.has(project.id)
  );
  const selectedCount = projects.filter((project) =>
    selectedProjectIds.has(project.id)
  ).length;

  return (
    <Card className="rounded-xl">
      <CardContent className="pt-1 pb-4 px-4 space-y-4">
        {projects.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-16 text-center">
            <p className="text-muted-foreground">暂无 Compose 编排项目</p>
            <Button onClick={onCreate} className="mt-4">
              <Plus className="h-4 w-4 mr-2" />
              创建编排项目
            </Button>
          </div>
        ) : (
          <>
            {/* 头部工具栏 */}
            <div className="flex items-center gap-3 flex-wrap">
              <div className="flex items-center gap-2">
                <Layers className="h-4 w-4 text-muted-foreground" />
                <h2 className="text-sm font-medium">编排项目</h2>
                <span className="text-xs text-muted-foreground">
                  共 {filteredProjects.length} 个
                </span>
              </div>

              <div className="flex items-center gap-2 flex-1 min-w-[180px]">
                <div className="relative w-56 shrink-0">
                  <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground/60 pointer-events-none" />
                  <Input
                    placeholder="搜索项目名称…"
                    value={searchQuery}
                    onChange={(e) => {
                      setSearchQuery(e.target.value);
                      onSelectedProjectIdsChange(new Set());
                    }}
                    className="pl-8 pr-7 h-8 w-full rounded-full border border-black/25 bg-background text-sm shadow-none placeholder:text-muted-foreground/60 focus-visible:ring-0"
                    spellCheck={false}
                    autoComplete="off"
                  />
                  {searchQuery && (
                    <button
                      aria-label="清空项目搜索"
                      onClick={() => {
                        setSearchQuery("");
                        onSelectedProjectIdsChange(new Set());
                      }}
                      className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground/60 hover:text-foreground"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  )}
                </div>
              </div>

              <div className="flex items-center gap-2 ml-auto">
                <Button
                  size="sm"
                  variant={selectionMode ? "secondary" : "outline"}
                  className="h-8 text-xs"
                  onClick={() => {
                    setSelectionMode((current) => !current);
                    if (selectionMode) onSelectedProjectIdsChange(new Set());
                  }}
                  disabled={isBatchActionPending}
                >
                  {selectionMode ? (
                    <X className="mr-1 h-3.5 w-3.5" />
                  ) : (
                    <ListChecks className="mr-1 h-3.5 w-3.5" />
                  )}
                  {selectionMode ? "退出批量管理" : "批量管理"}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8 text-xs"
                  onClick={onRefetch}
                  disabled={isLoading || isRefetching}
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 mr-1 ${isRefetching ? "animate-spin" : ""}`}
                  />
                  刷新
                </Button>
                <Button size="sm" className="h-8 text-xs" onClick={onCreate}>
                  <Plus className="h-3.5 w-3.5 mr-1" />
                  创建
                </Button>
              </div>
            </div>

            {selectionMode && (
              <div className="flex flex-col gap-3 rounded-xl border border-primary/15 bg-primary/[0.035] px-3 py-2.5 sm:flex-row sm:flex-wrap sm:items-center">
                <div className="flex min-w-0 flex-wrap items-center gap-3">
                  <StackSelectionCheckbox
                    ariaLabel="全选当前筛选结果中的可维护项目"
                    label="全选当前结果"
                    checked={allFilteredSelected}
                    indeterminate={someFilteredSelected && !allFilteredSelected}
                    disabled={
                      selectableFilteredProjects.length === 0 || isBatchActionPending
                    }
                    onCheckedChange={(checked) => {
                      const next = new Set(selectedProjectIds);
                      for (const project of selectableFilteredProjects) {
                        if (checked) next.add(project.id);
                        else next.delete(project.id);
                      }
                      onSelectedProjectIdsChange(next);
                    }}
                  />
                  <span className="hidden h-4 w-px bg-border sm:block" />
                  <span
                    aria-live="polite"
                    className="inline-flex items-center rounded-md bg-primary/10 px-2 py-1 text-xs font-medium text-primary"
                  >
                    已选 {selectedCount} 项
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2 sm:ml-auto">
                  {selectedCount > 0 && (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="h-8 px-2 text-xs text-muted-foreground"
                      onClick={() => onSelectedProjectIdsChange(new Set())}
                      disabled={isBatchActionPending}
                    >
                      清空
                    </Button>
                  )}
                  <Button
                    type="button"
                    size="sm"
                    className="h-8 px-3 text-xs"
                    onClick={onBatchStart}
                    disabled={selectedCount === 0 || isBatchActionPending}
                  >
                    <Play className="mr-1.5 h-3.5 w-3.5 fill-current" aria-hidden="true" />
                    批量启动
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-8 border-destructive/25 bg-background px-3 text-xs text-destructive hover:bg-destructive/10 hover:text-destructive"
                    onClick={onBatchStop}
                    disabled={selectedCount === 0 || isBatchActionPending}
                  >
                    <Square className="mr-1.5 h-3 w-3 fill-current" aria-hidden="true" />
                    批量停止
                  </Button>
                </div>
              </div>
            )}

            {filteredProjects.length === 0 ? (
              <p className="text-muted-foreground text-center py-12 text-sm border rounded-xl bg-card">
                未找到匹配的项目
              </p>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
                {filteredProjects.map((project) => (
                  <StackCard
                    key={project.id}
                    project={project}
                    containers={containersByProject.get(project.project_name) || []}
                    onViewDetail={onViewDetail}
                    onViewLogs={onViewLogs}
                    onViewVersions={onViewVersions}
                    onEdit={onEdit}
                    onDelete={onDelete}
                    onAction={onAction}
                    isActionPending={pendingProjectId === project.id}
                    selected={selectionMode && selectedProjectIds.has(project.id)}
                    selectionEnabled={selectionMode}
                    selectionDisabled={!project.compose_available || isBatchActionPending}
                    onSelectedChange={(selected) => {
                      const next = new Set(selectedProjectIds);
                      if (selected) next.add(project.id);
                      else next.delete(project.id);
                      onSelectedProjectIdsChange(next);
                    }}
                  />
                ))}
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
