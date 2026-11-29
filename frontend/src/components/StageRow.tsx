import { ChevronRight, ChevronDown, Play } from "lucide-react";
import type { StageState } from "@/types";
import { STAGE_LABELS } from "@/types";
import { SubTaskRow } from "@/components/SubTaskRow";
import { ProgressBar } from "@/components/ProgressBar";

interface StageRowProps {
  stage: string;
  stageState: StageState;
  expanded: boolean;
  onToggleStage: () => void;
  onToggleTask: (task: string) => void;
  expandedTasks: Record<string, boolean>;
}

export function StageRow({ stage, stageState, expanded, onToggleStage, onToggleTask, expandedTasks }: StageRowProps) {
  const tasks = stageState.tasks;
  const taskKeys = Object.keys(tasks);
  const doneCount = taskKeys.filter((k) => tasks[k].status === "done").length;
  const failedCount = taskKeys.filter((k) => tasks[k].status === "failed").length;
  const runningCount = taskKeys.filter((k) => tasks[k].status === "running").length;
  const completedCount = doneCount + failedCount;
  const stageProgress = taskKeys.length > 0 ? (completedCount / taskKeys.length) * 100 : 0;

  const stageStatus = failedCount > 0 ? "failed" : runningCount > 0 ? "running" : doneCount === taskKeys.length && taskKeys.length > 0 ? "done" : "pending";
  const statusColorCls = statusColor(stageStatus);

  return (
    <div className="stage-row min-w-0 shrink-0 overflow-hidden rounded-2xl border border-ink-100 bg-white shadow-sm">
      <button
        type="button"
        className="flex w-full min-w-0 items-center gap-3 bg-ink-50/80 px-3 py-3 text-left transition-colors hover:bg-brand-50/60 sm:px-4"
        onClick={onToggleStage}
        aria-expanded={expanded}
      >
        {expanded ? (
          <ChevronDown className="h-4 w-4 shrink-0 text-ink-400" />
        ) : (
          <ChevronRight className="h-4 w-4 shrink-0 text-ink-400" />
        )}
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-brand-100">
          <Play className="h-4 w-4 text-brand-700" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-semibold text-ink-900">{STAGE_LABELS[stage] ?? stage}</div>
          <div className="text-xs text-ink-500">{completedCount}/{taskKeys.length} tasks complete</div>
        </div>
        <span className={`shrink-0 rounded-full border px-2 py-1 text-[9px] font-bold uppercase tracking-wide ${statusColorCls}`}>
          {stageStatus}
        </span>
      </button>
      <div className="px-3 pt-3 sm:px-4">
        <ProgressBar value={stageProgress} label={`${STAGE_LABELS[stage] ?? stage} stage progress`} className="h-1.5" />
      </div>
      {expanded && (
        <div className="divide-y divide-ink-50 px-2 pb-2 pt-1 sm:px-3">
          {taskKeys.map((task) => {
            const state = tasks[task];
            const isExpanded = expandedTasks[task] === true;
            return (
              <SubTaskRow
                key={task}
                task={task}
                state={state}
                expanded={isExpanded}
                onToggle={() => onToggleTask(task)}
              />
            );
          })}
        </div>
      )}
    </div>
  );
}

function statusColor(status: string): string {
  switch (status) {
    case "pending": return "text-ink-500 border border-ink-100 bg-ink-50";
    case "running": return "text-brand-600 border border-brand-100 bg-brand-50";
    case "done": return "text-emerald-700 border border-emerald-100 bg-emerald-50";
    case "failed": return "text-rose-700 border border-rose-100 bg-rose-50";
    case "skipped": return "text-ink-400 border border-ink-200 bg-ink-100";
    default: return "text-ink-500";
  }
}
