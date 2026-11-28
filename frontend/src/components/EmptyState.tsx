import { Upload, AlertCircle, RefreshCw } from "lucide-react";
import { UploadIcon } from "@/components/UploadIcon";

export function EmptyState({ onFile }: { onFile: (file: File) => void }) {
  return (
    <div className="flex flex-col items-center justify-center h-full">
      <div className="w-20 h-20 rounded-2xl border border-ink-200 bg-white flex items-center justify-center mb-6 shadow-sm">
        <Upload className="w-10 h-10 text-brand-600" />
      </div>
      <h2 className="text-lg font-semibold text-ink-900 mb-2">Upload a document</h2>
      <p className="text-ink-500 text-center max-w-md mb-8">
        Start the EGCA Phase 1 pipeline by uploading a PDF, DOCX, or TXT file. Every stage and sub-task
        will stream live as it runs.
      </p>
      <UploadIcon onFile={onFile} />
    </div>
  );
}

export function ErrorState({ reason, onRetry }: { reason: string; onRetry: () => void }) {
  return (
    <div className="flex flex-col items-center justify-center h-full text-center">
      <div className="w-16 h-16 rounded-full bg-rose-50 flex items-center justify-center mb-6">
        <AlertCircle className="w-8 h-8 text-rose-600" />
      </div>
      <h2 className="text-lg font-semibold text-ink-900 mb-2">Processing failed</h2>
      <p className="text-ink-500 max-w-md mb-6">{reason}</p>
      <button
        onClick={onRetry}
        className="px-5 py-2 rounded-xl border border-brand-200 bg-brand-50 text-brand-700 font-medium hover:bg-brand-100 transition flex items-center gap-2"
      >
        <RefreshCw className="w-4 h-4" /> Retry
      </button>
    </div>
  );
}
