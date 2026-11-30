import { AlertCircle, RefreshCw, ShieldCheck, ScanText, ListTree } from "lucide-react";
import { UploadIcon } from "@/components/UploadIcon";

const STEPS = [
  { icon: ShieldCheck, title: "Screened", text: "Malware, active content, hidden text and prompt-injection checks" },
  { icon: ScanText, title: "Read", text: "Text layer verified against the rendered page; scans and photos are OCR'd" },
  { icon: ListTree, title: "Structured", text: "Sections, experience, education and skills, each traced to the page" },
];

export function EmptyState({ onFile }: { onFile: (file: File) => void }) {
  return (
    <div className="flex flex-1 items-center justify-center px-4 py-10">
      <div className="w-full max-w-2xl">
        <div className="mb-6 text-center">
          <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-brand-700">Document intelligence</p>
          <h1 className="mt-1 text-xl font-semibold text-ink-900 sm:text-2xl">Verify and structure a resume</h1>
          <p className="mx-auto mt-2 max-w-md text-sm text-ink-500">
            Every result is sealed: what was extracted, what was hidden, and why the verdict was given.
          </p>
        </div>
        <UploadIcon onFile={onFile} />
        <ul className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-3">
          {STEPS.map((s) => (
            <li key={s.title} className="rounded-2xl border border-ink-100 bg-white p-4 shadow-sm">
              <s.icon className="h-5 w-5 text-brand-700" aria-hidden="true" />
              <p className="mt-2 text-sm font-semibold text-ink-900">{s.title}</p>
              <p className="mt-1 text-xs leading-5 text-ink-500">{s.text}</p>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

export function ErrorState({
  reason,
  stage,
  onRetry,
}: {
  reason: string;
  stage?: string;
  onRetry: () => void;
}) {
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center overflow-x-hidden bg-ink-50 px-4 py-8 text-center">
      <section className="w-full max-w-lg rounded-3xl border border-ink-100 bg-white p-6 shadow-sm sm:p-8">
        <div className="mx-auto mb-5 flex h-14 w-14 items-center justify-center rounded-2xl bg-rose-50">
          <AlertCircle className="h-7 w-7 text-rose-600" />
        </div>
        <p className="mb-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-rose-700">Pipeline stopped</p>
        <h2 className="mb-3 text-lg font-semibold text-ink-900">Processing failed</h2>
        {stage && (
          <p className="mx-auto mb-3 w-fit max-w-full break-words rounded-full bg-rose-50 px-3 py-1 text-xs font-medium text-rose-700">
            Failed stage: {stage}
          </p>
        )}
        <p className="mx-auto mb-6 max-w-md break-words text-sm leading-6 text-ink-500">{reason}</p>
        <button
          type="button"
          onClick={onRetry}
          className="mx-auto inline-flex items-center gap-2 rounded-xl bg-brand-700 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-brand-800 focus:outline-none focus-visible:ring-4 focus-visible:ring-brand-100"
        >
          <RefreshCw className="h-4 w-4" /> Retry
        </button>
      </section>
    </div>
  );
}
