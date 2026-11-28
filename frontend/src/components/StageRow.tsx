import { ChevronRight, ChevronDown, Play } from "lucide-react";
import type { StageState } from "@/types";
import { STAGE_LABELS } from "@/types";
import { SubTaskRow } from "@/components/SubTaskRow";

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

  const stageStatus = failedCount > 0 ? "failed" : runningCount > 0 ? "running" : doneCount === taskKeys.length && taskKeys.length > 0 ? "done" : "pending";
  const statusColorCls = statusColor(stageStatus);

  return (
    <div className="stage-row rounded-xl border border-ink-100 bg-white overflow-hidden">
      <div className="flex items-center justify-between px-4 py-3 border-b border-ink-50 cursor-pointer bg-ink-50" onClick={onToggleStage}>
        <div className="flex items-center gap-3">
          <button onClick={(e) => { e.stopPropagation(); onToggleStage(); }} className="p-1 text-ink-400 hover:text-ink-600">
            {expanded ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
          </button>
          <div className="w-7 flex-shrink-0">
            <Play className="w-4 h-4 text-brand-600" />
          </div>
        <div className="min-w-0">
          <div className="text-sm font-semibold text-ink-900 truncate">{STAGE_LABELS[stage] ?? stage}</div>
          <div className="text-xs text-ink-500">{doneCount}/{taskKeys.length} tasks</div>
        </div>
        </div>
        <div className={`text-[10px] font-bold uppercase tracking-wider ${statusColorCls}`}>
          {stageStatus}
        </div>
      </div>
      {expanded && (
        <div className="divide-y divide-ink-50">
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
