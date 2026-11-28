import { useState } from "react";
import { useJobStore } from "@/store/useJobStore";
import { StageRow } from "@/components/StageRow";
import { STAGE_ORDER } from "@/types";

interface StageTrackerProps {
  collapsed?: boolean;
}

export function StageTracker({ collapsed = false }: StageTrackerProps) {
  const stages = useJobStore((s) => s.stages);
  const progress = useJobStore((s) => s.progress());
  const [expandedTasks, setExpandedTasks] = useState<Record<string, boolean>>({});

  const onToggleTask = (task: string) => {
    setExpandedTasks((prev) => ({ ...prev, [task]: !prev[task] }));
  };

  return (
    <div className={`static md:sticky md:top-4 h-auto md:h-[calc(100vh-8rem)] w-full overflow-y-auto flex flex-col gap-3 ${collapsed ? "hidden md:block" : "block"}`}>
      <div className="flex items-center justify-between px-3 py-2 bg-white rounded-xl border border-ink-100 shadow-sm mb-1">
        <div className="flex items-center gap-2">
          <div className="w-2 h-2 rounded-full bg-brand-600" />
          <span className="text-xs font-semibold text-ink-900 uppercase tracking-wider">Live tracker</span>
        </div>
        <div className="text-xs font-mono text-ink-500">{progress}%</div>
      </div>
      {STAGE_ORDER.map((stage) => {
        const stageState = stages[stage];
        if (!stageState) return null;
        return (
          <StageRow
            key={stage}
            stage={stage}
            stageState={stageState}
            expanded={true}
            onToggleStage={() => {}}
            onToggleTask={onToggleTask}
            expandedTasks={expandedTasks}
          />
        );
      })}
    </div>
  );
}
