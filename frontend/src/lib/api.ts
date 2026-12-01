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

/** ADR-048: optional API key (backend EGCA_API_KEY); sent as a header, or as a
 *  query parameter where the browser cannot add headers (EventSource, <img>). */
const API_KEY = (import.meta.env.VITE_API_KEY || "").trim();

export function authHeaders(): Record<string, string> {
  return API_KEY ? { "X-API-Key": API_KEY } : {};
}

export function withKey(url: string): string {
  return API_KEY ? `${url}${url.includes("?") ? "&" : "?"}api_key=${encodeURIComponent(API_KEY)}` : url;
}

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
  const res = await fetch(join(VITE_API_BASE, "/upload"), { method: "POST", body: form, headers: authHeaders() });
  await okOrThrow(res, "Upload failed");
  return res.json();
}

export async function getJobResult(jobId: string): Promise<JobResult> {
  const res = await fetch(join(VITE_API_BASE, `/jobs/${jobId}/result`), { headers: authHeaders() });
  await okOrThrow(res, "Result fetch failed");
  return res.json();
}

export async function getAuditLog(): Promise<{ entries: AuditEntry[]; chain_verified: boolean }> {
  const res = await fetch(join(VITE_API_BASE, "/audit/log"), { headers: authHeaders() });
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

export interface PagePreview {
  page: number;
  width_pt: number;
  height_pt: number;
}

/** ADR-047: in-memory page previews of a finished job (404 when unavailable). */
export async function getJobPages(jobId: string): Promise<PagePreview[]> {
  const res = await fetch(join(VITE_API_BASE, `/jobs/${jobId}/pages`), { headers: authHeaders() });
  await okOrThrow(res, "Preview fetch failed");
  const body = await res.json();
  return body.pages ?? [];
}

export function pageImageUrl(jobId: string, page: number): string {
  return withKey(join(VITE_API_BASE, `/jobs/${jobId}/pages/${page}.png`));
}
