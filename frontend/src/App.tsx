import { useEffect, useRef, useCallback, useState } from "react";
import { useJobStore } from "@/store/useJobStore";
import { EmptyState, ErrorState } from "@/components/EmptyState";
import { FileCard } from "@/components/FileCard";
import { StageTracker } from "@/components/StageTracker";
import { ResultView } from "@/components/ResultView";
import { postUpload, getJobResult, getHealth } from "@/lib/api";
import { openSSE } from "@/lib/sse";
import type { SubTaskEvent } from "@/types";

export default function App() {
  const phase = useJobStore((s) => s.phase);
  const jobId = useJobStore((s) => s.jobId);
  const fileCard = useJobStore((s) => s.fileCard);
  const error = useJobStore((s) => s.error);
  const setPhase = useJobStore((s) => s.setPhase);
  const setJob = useJobStore((s) => s.setJob);
  const applyEvent = useJobStore((s) => s.applyEvent);
  const setResult = useJobStore((s) => s.setResult);
  const setError = useJobStore((s) => s.setError);
  const setConnected = useJobStore((s) => s.setConnected);
  const reset = useJobStore((s) => s.reset);

  const [backendHealth, setBackendHealth] = useState<"unknown" | "ok" | "down">("unknown");
  const esRef = useRef<(() => void) | null>(null);

  // Startup health check — show banner if backend is unreachable
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const ok = await getHealth();
      if (!cancelled) setBackendHealth(ok ? "ok" : "down");
    })();
    return () => {
      cancelled = true;
    };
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
        // Backend sets sha256 on intake events; capture it for the file card
        if (event.stage === "intake" && event.task === "sha256" && event.output?.sha256) {
          const fc = fileCard;
          if (fc) {
            setJob(jobId, jobId, { ...fc, sha256: event.output.sha256 });
          }
        }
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
  }, [phase, jobId, applyEvent, setJob, fileCard, jobId]);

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
    return <ErrorState reason={error ?? "Unknown error"} onRetry={handleRetry} />;
  }

  if (phase === "complete") {
    return (
      <div className="min-h-dvh flex flex-col bg-ink-50 overflow-x-hidden">
        <header className="border-b border-ink-200 bg-white px-4 py-4 sm:px-6">
          <h1 className="text-lg font-semibold text-ink-900">EGCA Phase 1 — Document Pipeline</h1>
          <p className="text-xs text-ink-500">Results · Job {jobId?.slice(0, 8)}</p>
        </header>
        <div className="flex-1 overflow-hidden flex flex-col md:flex-row">
          <aside className="w-full md:w-80 border-b-0 md:border-b md:border-r border-ink-200 bg-white flex flex-col">
            <FileCard />
            <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-6 space-y-4">
              <ResultView />
            </div>
          </aside>
          <main className="flex-1 min-h-0 overflow-y-auto bg-white p-4 sm:p-6">
            <ResultView />
          </main>
        </div>
      </div>
    );
  }

  // IDLE or processing
  return (
    <div className="min-h-dvh flex flex-col bg-white overflow-x-hidden">
      {backendHealth === "down" && (
        <div className="bg-rose-50 border border-rose-200 px-4 py-2 flex items-center gap-3">
          <span className="text-rose-700 text-sm font-medium">Backend unreachable</span>
          <span className="text-rose-600 text-xs">
            Ensure the backend is running on port 8000 (or set VITE_API_BASE). Upload will fail until it's up.
          </span>
        </div>
      )}
      {phase === "idle" ? (
        <EmptyState onFile={handleFile} />
      ) : (
        // PROCESSING: left file card + right tracker (desktop), stacked (mobile)
        <div className="flex-1 overflow-hidden flex flex-col md:flex-row">
          <aside className="w-full md:w-80 shrink-0 border-b-0 md:border-b md:border-r border-ink-200 bg-white flex flex-col">
            <div className="p-4 sm:p-6 border-b border-ink-100">
              <h2 className="text-sm font-semibold text-ink-900">Upload</h2>
              <p className="text-xs text-ink-500 mt-1">Processing…</p>
            </div>
            <FileCard />
            <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-6">
              <div className="text-xs text-ink-400 text-center mb-4">
                Sub-tasks stream live on the right
              </div>
            </div>
          </aside>
          <main className="flex-1 min-h-0 overflow-y-auto bg-ink-50 p-4 sm:p-6">
            <header className="mb-4 sm:mb-6">
              <h2 className="text-lg font-semibold text-ink-900">Live stage tracker</h2>
              <p className="text-xs text-ink-500 mt-1">Pending → Running → Done/Failed · per-sub-task ms</p>
            </header>
            <StageTracker collapsed={false} />
          </main>
        </div>
      )}
    </div>
  );
}
