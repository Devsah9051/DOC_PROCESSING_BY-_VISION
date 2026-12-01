import type { SubTaskEvent } from "@/types";
import { VITE_API_BASE, join, withKey } from "./api";

export function openSSE(jobId: string, onEvent: (event: SubTaskEvent) => void, onClose?: () => void): () => void {
  const url = withKey(join(VITE_API_BASE, `/jobs/${jobId}/events`));
  const es = new EventSource(url, { withCredentials: true });

  es.onmessage = (ev: MessageEvent) => {
    try {
      const data = JSON.parse(ev.data);
      if (data && data.stage) {
        onEvent(data as SubTaskEvent);
      }
    } catch {
      // ignore malformed lines (e.g. keep-alive comments)
    }
  };

  es.onerror = () => {
    es.close();
    onClose?.();
  };

  return () => es.close();
}
