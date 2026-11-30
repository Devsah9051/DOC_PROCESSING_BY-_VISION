import { useEffect, useRef, useCallback } from "react";
import { useJobStore } from "@/store/useJobStore";
import { EmptyState, ErrorState } from "@/components/EmptyState";
import { FileCard } from "@/components/FileCard";
import { StageTracker } from "@/components/StageTracker";
import { ResultView } from "@/components/ResultView";
import { postUpload, getJobResult, getHealth } from "@/lib/api";
import { openSSE } from "@/lib/sse";
import type { SubTaskEvent } from "@/types";
import { CheckCircle2, Plus } from "lucide-react";

export default function App() {
  const phase = useJobStore((s) => s.phase);
  const jobId = useJobStore((s) => s.jobId);
  const result = useJobStore((s) => s.result);
  const stages = useJobStore((s) => s.stages);
  const error = useJobStore((s) => s.error);
  const setPhase = useJobStore((s) => s.setPhase);
  const setJob = useJobStore((s) => s.setJob);
  const applyEvent = useJobStore((s) => s.applyEvent);
  const setResult = useJobStore((s) => s.setResult);
  const setError = useJobStore((s) => s.setError);
  const setConnected = useJobStore((s) => s.setConnected);
  const reset = useJobStore((s) => s.reset);

  const esRef = useRef<(() => void) | null>(null);

  // Keep the startup health check without adding UI panels to the idle phase.
  useEffect(() => {
    void getHealth();
  }, []);

  const handleFile = useCallback(
    async (file: File) => {
      try {
        const uploaded = await postUpload(file);
        setJob(uploaded.job_id, uploaded.upload_id, {
          filename: file.name,
          content_type: file.type,
          size: file.size,
          sha256: "", // filled by backend on first event
          progress: 0,
        });
      } catch (err: any) {
        setError(err.message ?? "Upload failed");
        setPhase("error");
      }
    },
    [setJob, setError, setPhase]
  );

  // SSE connection when a job starts
  useEffect(() => {
    if (phase !== "processing" || !jobId) return;

    esRef.current = openSSE(
      jobId,
      (event: SubTaskEvent) => {
        applyEvent(event);
        // When seal done, fetch the final result
        if (event.stage === "normalise" && event.task === "seal" && event.status === "done") {
          fetchResult();
        }
      },
      () => {
        setConnected(false);
      }
    );

    return () => {
      esRef.current?.();
      esRef.current = null;
    };
  }, [phase, jobId, applyEvent, setConnected]);

  const fetchResult = useCallback(async () => {
    try {
      const result = await getJobResult(jobId!);
      setResult(result);
    } catch (err: any) {
      setError(err.message ?? "Failed to load result");
      setPhase("error");
    }
  }, [jobId, setResult, setError, setPhase]);

  const handleRetry = useCallback(() => {
    reset();
    setPhase("idle");
  }, [reset, setPhase]);

  if (phase === "error") {
    const failedStage = Object.values(stages).find((stage) =>
      Object.values(stage.tasks).some((task) => task.status === "failed")
    );
    return (
      <ErrorState
        reason={error ?? "Unknown error"}
        stage={failedStage?.label ?? (jobId ? "Result retrieval" : "Upload")}
        onRetry={handleRetry}
      />
    );
  }

  if (phase === "complete") {
    return (
      <div className="min-h-dvh flex flex-col overflow-x-hidden bg-ink-50">
        <header className="flex flex-col gap-3 border-b border-ink-200 bg-white px-4 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-700 text-xs font-bold tracking-wide text-white shadow-sm">
              EG
            </div>
            <div className="min-w-0">
              <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-brand-700">Document intelligence</p>
              <h1 className="break-words text-base font-semibold text-ink-900 sm:text-lg">EGCA Phase 1 — Document Pipeline</h1>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 sm:justify-end">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-700">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Complete
            </span>
            <span className="rounded-full border border-ink-200 bg-ink-50 px-3 py-1.5 font-mono text-[10px] text-ink-600">
              Job {jobId?.slice(0, 8) ?? "—"}
            </span>
            <button
              type="button"
              onClick={handleRetry}
              className="inline-flex items-center gap-1.5 rounded-full bg-brand-700 px-3 py-1.5 text-xs font-semibold text-white shadow-sm hover:bg-brand-800 focus:outline-none focus-visible:ring-4 focus-visible:ring-brand-100"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" /> New upload
            </button>
          </div>
        </header>
        <div className="flex-1 min-h-0 flex flex-col md:flex-row">
          <aside className="w-full md:w-80 shrink-0 border-b md:border-b-0 md:border-r border-ink-200 bg-white">
            <FileCard />
          </aside>
          <main className="flex-1 min-w-0 overflow-y-auto bg-ink-50 p-4 sm:p-6">
            <div className="mx-auto w-full max-w-7xl space-y-5">
              <StageTracker collapsed />
              {result ? (
                <ResultView />
              ) : (
                <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800">
                  The job completed without returning a result.{" "}
                  <button type="button" onClick={handleRetry} className="font-semibold underline">
                    Retry
                  </button>
                </div>
              )}
            </div>
          </main>
        </div>
      </div>
    );
  }

  if (phase === "idle") {
    return (
      <div className="min-h-dvh flex flex-col overflow-x-hidden bg-white">
        <EmptyState onFile={handleFile} />
      </div>
    );
  }

  return (
    <div className="min-h-dvh flex flex-col overflow-x-hidden bg-white">
      <div className="flex-1 min-h-0 flex flex-col md:flex-row">
        <aside className="w-full md:w-80 shrink-0 border-b md:border-b-0 md:border-r border-ink-200 bg-white">
          <div className="border-b border-ink-100 p-4 sm:p-6">
            <h2 className="text-sm font-semibold text-ink-900">Upload</h2>
            <p className="mt-1 text-xs text-ink-500">Processing…</p>
          </div>
          <FileCard />
        </aside>
        <main className="flex-1 min-w-0 overflow-y-auto bg-ink-50 p-4 sm:p-6">
          <div className="mx-auto w-full max-w-5xl">
            <header className="mb-4 sm:mb-6">
              <h2 className="text-lg font-semibold text-ink-900">Live stage tracker</h2>
              <p className="mt-1 text-xs text-ink-500">Pending → Running → Done/Failed · per-sub-task ms</p>
            </header>
            <StageTracker />
          </div>
        </main>
      </div>
    </div>
  );
}
