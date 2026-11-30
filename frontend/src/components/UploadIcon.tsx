import { useState } from "react";
import { Upload, AlertCircle } from "lucide-react";
import { formatBytes } from "@/utils/format";

interface UploadIconProps {
  onFile: (file: File) => void;
  maxBytes?: number;
  accept?: string;
}

export function UploadIcon({ onFile, maxBytes = 10_000_000, accept = ".pdf,.docx,.txt,.png,.jpg,.jpeg,.tif,.tiff,.bmp" }: UploadIconProps) {
  const [drag, setDrag] = useState(false);

  const handleFile = (file: File) => {
    if (file.size > maxBytes) {
      alert(`File too large: ${formatBytes(file.size)} (max ${formatBytes(maxBytes)})`);
      return;
    }
    const ext = file.name.toLowerCase().slice(file.name.lastIndexOf("."));
    if (!accept.split(",").map((s) => s.trim()).includes(ext)) {
      alert(`Unsupported file type: ${ext}`);
      return;
    }
    onFile(file);
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDrag(false);
    const file = e.dataTransfer.files[0];
    if (file) handleFile(file);
  };

  const onClick = () => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = accept;
    input.onchange = () => {
      const f = input.files?.[0];
      if (f) handleFile(f);
    };
    input.click();
  };

  return (
    <div
      className={`flex min-h-64 cursor-pointer flex-col items-center justify-center rounded-3xl border-2 border-dashed p-6 text-center shadow-sm transition-all focus:outline-none focus-visible:ring-4 focus-visible:ring-brand-100 sm:p-10 ${
        drag
          ? "border-brand-500 bg-brand-50 shadow-md"
          : "border-ink-200 bg-white hover:border-brand-300 hover:bg-brand-50/60"
      }`}
      onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
      onDragLeave={(e) => { e.preventDefault(); setDrag(false); }}
      onDrop={onDrop}
      onClick={onClick}
      role="button"
      tabIndex={0}
      aria-label="Choose a resume: PDF, Word, text or image file"
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(); } }}
    >
      {drag ? (
        <div className="flex items-center gap-2 mb-3 animate-pulse">
          <AlertCircle className="w-6 h-6 text-brand-600" />
          <span className="text-brand-600 font-medium">Drop file here</span>
        </div>
      ) : (
        <div className="mb-4 flex h-16 w-16 items-center justify-center rounded-2xl border border-brand-100 bg-brand-50 shadow-sm">
          <Upload className="h-7 w-7 text-brand-700" />
        </div>
      )}
      {!drag && <p className="text-sm font-semibold text-ink-900">Drop a resume to begin</p>}
      <p className="mt-1 text-xs text-ink-500">
        PDF, DOCX, TXT or a scan / photo (PNG, JPG, TIFF) <span aria-hidden="true">·</span> up to {formatBytes(maxBytes)}
      </p>
      <span className="mt-4 rounded-lg bg-ink-50 px-3 py-1.5 text-xs font-medium text-ink-600">
        or choose a file
      </span>
    </div>
  );
}
