import { create } from "zustand";
import type { JobStore, StageState } from "@/types";
import { STAGE_SUBTASKS } from "@/types";

const emptyStage = (name: string, label: string): StageState => ({
  name,
  label,
  tasks: Object.fromEntries(
    STAGE_SUBTASKS[name].map((t) => [t, { status: "pending" as const }])
  ),
});

const initialStages: Record<string, StageState> = {};
Object.keys(STAGE_SUBTASKS).forEach((s) => {
  initialStages[s] = emptyStage(s, s.charAt(0).toUpperCase() + s.slice(1));
});

export const useJobStore = create<JobStore>((set, get) => ({
  phase: "idle",
  jobId: null,
  uploadId: null,
  fileCard: null,
  stages: initialStages,
  result: null,
  error: null,
  connected: false,

  setPhase: (phase) => set({ phase }),

  setJob: (jobId, uploadId, fileCard) =>
    set({
      jobId,
      uploadId,
      fileCard,
      phase: "processing",
      error: null,
      stages: initialStages,
      result: null,
      connected: true,
    }),

  applyEvent: (event) => {
    const { stages } = get();
    const stage = stages[event.stage];
    if (!stage) return;
    const next = { ...stage, tasks: { ...stage.tasks } };
    next.tasks[event.task] = {
      status: event.status,
      ms: event.ms ?? null,
      output: event.output ?? undefined,
      started_at: event.started_at ?? undefined,
      ended_at: event.ended_at ?? undefined,
    };
    const currentFileCard = get().fileCard;
    const fileCard =
      currentFileCard &&
      event.stage === "intake" &&
      event.task === "sha256" &&
      event.output?.sha256
        ? { ...currentFileCard, sha256: event.output.sha256 }
        : currentFileCard;
    set({ stages: { ...stages, [event.stage]: next }, fileCard });
  },

  setResult: (result) => set({ phase: "complete", result, connected: false }),

  setError: (error) => set({ phase: "error", error, connected: false }),

  setConnected: (connected) => set({ connected }),

  reset: () =>
    set({
      phase: "idle",
      jobId: null,
      uploadId: null,
      fileCard: null,
      stages: initialStages,
      result: null,
      error: null,
      connected: false,
    }),

  progress: () => {
    const { stages } = get();
    let done = 0;
    let total = 0;
    for (const stage of Object.values(stages)) {
      for (const t of Object.values(stage.tasks)) {
        total += 1;
        if (t.status === "done") done += 1;
        else if (t.status === "failed") done += 1;
      }
    }
    return total === 0 ? 0 : Math.round((done / total) * 100);
  },
}));
