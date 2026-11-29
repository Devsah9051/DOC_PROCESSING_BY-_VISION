import type { JobResult, SubTaskEvent } from "@/types";
import type { AuditEntry } from "@/components/AuditLog";

const VITE_API_BASE = (import.meta.env.VITE_API_BASE || "http://localhost:8000").replace(
  /\/+$/,
  "");

export { VITE_API_BASE };

function join(base: string, path: string): string {
  return `${base}${path.startsWith("/") ? path : "/" + path}`;
}

export { join };

async function okOrThrow(res: Response, context: string): Promise<void> {
  if (res.ok) return;
  let text = "";
  try {
    text = await res.text();
  } catch {
    // ignore
  }
  throw new Error(`${context}: ${res.status} ${text ? "— " + text : ""}`);
}

export async function postUpload(file: File, uploadId?: string): Promise<{
  job_id: string;
  upload_id: string;
  status: string;
}> {
  const form = new FormData();
  form.append("file", file);
  if (uploadId) form.append("upload_id", uploadId);
  const res = await fetch(join(VITE_API_BASE, "/upload"), { method: "POST", body: form });
  await okOrThrow(res, "Upload failed");
  return res.json();
}

export async function getJobResult(jobId: string): Promise<JobResult> {
  const res = await fetch(join(VITE_API_BASE, `/jobs/${jobId}/result`));
  await okOrThrow(res, "Result fetch failed");
  return res.json();
}

export async function getAuditLog(): Promise<{ entries: AuditEntry[]; chain_verified: boolean }> {
  const res = await fetch(join(VITE_API_BASE, "/audit/log"));
  await okOrThrow(res, "Audit log fetch failed");
  return res.json();
}

export async function getHealth(): Promise<boolean> {
  try {
    const res = await fetch(`${VITE_API_BASE}/health`, { signal: AbortSignal.timeout(3000) });
    return res.ok;
  } catch {
    return false;
  }
}

export function sseUrl(jobId: string): string {
  return join(VITE_API_BASE, `/jobs/${jobId}/events`);
}

export type { SubTaskEvent };
