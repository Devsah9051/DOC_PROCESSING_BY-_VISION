import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useJobStore } from "@/store/useJobStore";
import { StageRow } from "@/components/StageRow";
import { ProgressBar } from "@/components/ProgressBar";
import { STAGE_ORDER } from "@/types";

interface StageTrackerProps {
  collapsed?: boolean;
}

export function StageTracker({ collapsed = false }: StageTrackerProps) {
  const stages = useJobStore((s) => s.stages);
  const progress = useJobStore((s) => s.progress());
  const [expandedTasks, setExpandedTasks] = useState<Record<string, boolean>>({});
  const [collapsedStages, setCollapsedStages] = useState<Record<string, boolean>>({});
  const [isExpanded, setIsExpanded] = useState(!collapsed);

  const onToggleTask = (task: string) => {
    setExpandedTasks((prev) => ({ ...prev, [task]: !prev[task] }));
  };

  return (
    <div
      className={`w-full min-w-0 ${
        isExpanded
          ? "static flex flex-col gap-3 md:sticky md:top-4 md:h-[calc(100dvh-2rem)] md:overflow-y-auto"
          : "md:sticky md:top-4"
      }`}
    >
      {collapsed && !isExpanded ? (
        <div className="rounded-xl border border-ink-100 bg-white p-3 shadow-sm">
          <div className="flex items-center justify-between gap-3">
            <div className="flex min-w-0 items-center gap-2">
              <div className="h-2 w-2 shrink-0 rounded-full bg-brand-600" />
              <span className="truncate text-xs font-semibold uppercase tracking-wider text-ink-900">
                Pipeline tracker
              </span>
              <span className="shrink-0 font-mono text-xs text-ink-500">{progress}%</span>
            </div>
            <button
              type="button"
              onClick={() => setIsExpanded(true)}
              className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-brand-700 hover:bg-brand-50"
              aria-expanded={false}
            >
              <ChevronRight className="h-4 w-4" />
              Stages
            </button>
          </div>
          <ProgressBar value={progress} label="Overall pipeline progress" className="mt-2 h-1.5" />
        </div>
      ) : (
        <>
          {collapsed && (
            <button
              type="button"
              onClick={() => setIsExpanded(false)}
              className="w-full shrink-0 rounded-xl border border-ink-100 bg-white px-3 py-2 text-left text-xs font-medium text-brand-700 shadow-sm hover:bg-brand-50"
              aria-expanded={true}
            >
              <ChevronDown className="mr-1 inline h-4 w-4" />
              Collapse stage tracker
            </button>
          )}
          <div className="mb-1 shrink-0 rounded-xl border border-ink-100 bg-white px-3 py-3 shadow-sm">
            <div className="flex items-center gap-2">
              <div className="h-2 w-2 rounded-full bg-brand-600" />
              <span className="text-xs font-semibold uppercase tracking-wider text-ink-900">Live tracker</span>
            </div>
            <div className="mt-2 flex items-center justify-between font-mono text-xs text-ink-500">
              <span>Overall progress</span>
              <span aria-live="polite">{progress}%</span>
            </div>
            <ProgressBar value={progress} label="Overall pipeline progress" className="mt-1.5" />
          </div>
          {STAGE_ORDER.map((stage) => {
            const stageState = stages[stage];
            if (!stageState) return null;
            return (
              <StageRow
                key={stage}
                stage={stage}
                stageState={stageState}
                expanded={!collapsedStages[stage]}
                onToggleStage={() =>
                  setCollapsedStages((prev) => ({ ...prev, [stage]: !prev[stage] }))
                }
                onToggleTask={onToggleTask}
                expandedTasks={expandedTasks}
              />
            );
          })}
        </>
      )}
    </div>
  );
}
