import { Copy, X, FileText } from "lucide-react";
import { useJobStore } from "@/store/useJobStore";
import { formatBytes, shortenHash } from "@/utils/format";
import { ProgressBar } from "@/components/ProgressBar";

export function FileCard() {
  const fileCard = useJobStore((s) => s.fileCard);
  const phase = useJobStore((s) => s.phase);
  const progress = useJobStore((s) => s.progress());
  const setPhase = useJobStore((s) => s.setPhase);
  const reset = useJobStore((s) => s.reset);

  if (!fileCard) return null;

  const copySha = () => {
    navigator.clipboard.writeText(fileCard.sha256);
  };

  const handleCancel = () => {
    setPhase("idle");
    reset();
  };
  const clearLabel = phase === "complete" ? "Start another document" : "Cancel processing";

  return (
    <div className="glass-panel flex min-w-0 flex-col gap-4 break-words p-4 sm:p-6">
      <div className="flex min-w-0 items-start justify-between gap-3">
        <div className="flex min-w-0 flex-1 items-start gap-3">
          <FileText className="mt-0.5 h-5 w-5 shrink-0 text-ink-500" />
          <div className="min-w-0 flex-1">
            <div className="text-sm font-medium text-ink-900 truncate" title={fileCard.filename}>
              {fileCard.filename}
            </div>
            <div className="break-words text-xs leading-5 text-ink-500">
              {fileCard.content_type} • {formatBytes(fileCard.size)}
            </div>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            onClick={copySha}
            className="p-2 rounded-md border border-ink-200 bg-white text-ink-600 hover:bg-ink-50 transition"
            title="Copy SHA-256"
            aria-label="Copy SHA-256"
          >
            <Copy className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={handleCancel}
            className="rounded-md border border-ink-200 bg-white p-2 text-ink-600 transition hover:bg-rose-50 hover:text-rose-600"
            title={clearLabel}
            aria-label={clearLabel}
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div className="mt-2">
        <div className="flex justify-between text-xs text-ink-500 mb-1">
          <span>SHA-256</span>
          <span className="max-w-[70%] break-all text-right font-mono text-[10px]">
            {shortenHash(fileCard.sha256, 40)}
          </span>
        </div>
        <ProgressBar value={progress} label="Overall job progress" />
        <div className="flex justify-between text-xs text-ink-500 mt-1">
          <span>Progress</span>
          <span aria-live="polite">{progress}%</span>
        </div>
      </div>
    </div>
  );
}
