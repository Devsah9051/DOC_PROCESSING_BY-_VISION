import { useState } from "react";
import { Upload, AlertCircle } from "lucide-react";
import { formatBytes } from "@/utils/format";

interface UploadIconProps {
  onFile: (file: File) => void;
  maxBytes?: number;
  accept?: string;
}

export function UploadIcon({ onFile, maxBytes = 10_000_000, accept = ".pdf,.docx,.txt" }: UploadIconProps) {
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
      className="flex flex-col items-center justify-center rounded-2xl border-2 border-dashed border-ink-200 bg-brand-50/5 p-8 text-center transition-all hover:border-brand-300 hover:bg-brand-100"
      onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
      onDragLeave={(e) => { e.preventDefault(); setDrag(false); }}
      onDrop={onDrop}
      onClick={onClick}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(); } }}
    >
      {drag ? (
        <div className="flex items-center gap-2 mb-3 animate-pulse">
          <AlertCircle className="w-6 h-6 text-brand-600" />
          <span className="text-brand-600 font-medium">Drop file here</span>
        </div>
      ) : (
        <div className="w-14 h-14 rounded-xl bg-white border border-ink-100 flex items-center justify-center mb-4 shadow-sm">
          <Upload className="w-7 h-7 text-brand-600" />
        </div>
      )}
      <p className="text-ink-700 font-medium text-sm">Drop a PDF, DOCX, or TXT file</p>
      <p className="text-ink-400 text-xs mt-1">or click to browse • Max {formatBytes(maxBytes)}</p>
    </div>
  );
}
