import { Copy, X, FileText } from "lucide-react";
import { useJobStore } from "@/store/useJobStore";
import { formatBytes, shortenHash } from "@/utils/format";

export function FileCard() {
  const fileCard = useJobStore((s) => s.fileCard);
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

  return (
    <div className="glass-panel p-4 sm:p-6 flex flex-col gap-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <FileText className="w-5 h-5 text-ink-500" />
          <div className="min-w-0">
            <div className="text-sm font-medium text-ink-900 truncate" title={fileCard.filename}>
              {fileCard.filename}
            </div>
            <div className="text-xs text-ink-500">
              {fileCard.content_type} • {formatBytes(fileCard.size)}
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={copySha}
            className="p-2 rounded-md border border-ink-200 bg-white text-ink-600 hover:bg-ink-50 transition"
            title="Copy SHA-256"
          >
            <Copy className="w-4 h-4" />
          </button>
          <button
            onClick={handleCancel}
            className="p-2 rounded-md border border-ink-200 bg-white text-ink-600 hover:bg-rose-50 hover:text-rose-600 transition"
            title="Cancel"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div className="mt-2">
        <div className="flex justify-between text-xs text-ink-500 mb-1">
          <span>SHA-256</span>
          <span className="font-mono text-[10px]">{shortenHash(fileCard.sha256, 40)}</span>
        </div>
        <div className="w-full bg-ink-100 rounded-full h-2">
          <div
            className="h-full bg-brand-600 rounded-full transition-all duration-300"
            style={{ width: `${progress}%` }}
          />
        </div>
        <div className="flex justify-between text-xs text-ink-500 mt-1">
          <span>Progress</span>
          <span>{progress}%</span>
        </div>
      </div>
    </div>
  );
}
