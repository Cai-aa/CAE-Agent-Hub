import type {
  BackendMode,
  HealthResponse,
  LLMConfig,
  ModularCheckResult,
  ModularSessionItem,
  ModularStatePayload,
  RefusalAlert,
  RunFrameData,
  RunFramesMeta,
  SnapshotGeometry,
  WorkspaceState,
} from './types';

declare global {
  interface Window {
    peripilotElectron?: {
      getBridgeUrl: () => Promise<string>;
      restartBridge: () => Promise<any>;
      platform: string;
    };
  }
}

let cachedBaseUrl = 'http://127.0.0.1:8765';

export async function initBridgeUrl(): Promise<string> {
  if (window.peripilotElectron?.getBridgeUrl) {
    try {
      cachedBaseUrl = await window.peripilotElectron.getBridgeUrl();
    } catch {
      cachedBaseUrl = 'http://127.0.0.1:8765';
    }
  }
  return cachedBaseUrl;
}

export function getBridgeUrl(): string {
  return cachedBaseUrl;
}

async function apiJson<T = any>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${cachedBaseUrl}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
  });
  const data = await res.json();
  if (!res.ok && data?.ok === undefined) {
    throw new Error(data?.message || `HTTP ${res.status}`);
  }
  return data as T;
}

export function decodeFloat32B64(b64: string): Float32Array {
  if (!b64) return new Float32Array(0);
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    bytes[i] = bin.charCodeAt(i);
  }
  return new Float32Array(bytes.buffer);
}

export const api = {
  health: () => apiJson<HealthResponse>('/api/health'),

  setBackend: (payload: {
    mode?: BackendMode;
    remote_url?: string;
    remote_token?: string;
    ssh_hint?: string;
    test_remote?: boolean;
  }) => apiJson('/api/backend', { method: 'POST', body: JSON.stringify(payload) }),

  workspaceState: (wsId: string) =>
    apiJson<{ ok: boolean; data: WorkspaceState; message?: string }>(`/api/workspaces/${encodeURIComponent(wsId)}/state`),

  clonePreset: (presetId: string, workspaceId?: string) =>
    apiJson<{ ok: boolean; data: WorkspaceState; message?: string }>(
      `/api/presets/${encodeURIComponent(presetId)}/clone`,
      { method: 'POST', body: JSON.stringify({ workspace_id: workspaceId }) }
    ),

  runTool: (wsId: string, tool: string, args: Record<string, any>) =>
    apiJson<{ ok: boolean; code?: string; data?: any; message?: string }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/tool`,
      { method: 'POST', body: JSON.stringify({ tool, args }) }
    ),

  testS0Refusal: (wsId: string, specId?: string, value = 0.008) =>
    apiJson<{ ok: boolean; data: RefusalAlert }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/scenarios/test_s0_refusal`,
      { method: 'POST', body: JSON.stringify({ spec_id: specId, value }) }
    ),

  submitAsync: (wsId: string, payload: { spec_id?: string; snapshot_id?: string; full_pipeline?: boolean }) =>
    apiJson<{ ok: boolean; data?: { job_id: string }; message?: string }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/runs/submit_async`,
      { method: 'POST', body: JSON.stringify(payload) }
    ),

  replayRun: (wsId: string, runId: string) =>
    apiJson<{ ok: boolean; data?: any; message?: string }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/runs/${encodeURIComponent(runId)}/replay`,
      { method: 'POST', body: JSON.stringify({}) }
    ),

  snapshotGeometry: (wsId: string, snapId: string) =>
    apiJson<{ ok: boolean; data: SnapshotGeometry }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/snapshots/${encodeURIComponent(snapId)}/geometry`
    ),

  runFramesMeta: (wsId: string, runId: string) =>
    apiJson<{ ok: boolean; data: RunFramesMeta }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/runs/${encodeURIComponent(runId)}/frames/meta`
    ),

  runFrame: (wsId: string, runId: string, step: number) =>
    apiJson<{ ok: boolean; data: RunFrameData }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/runs/${encodeURIComponent(runId)}/frames/${step}`
    ),

  chat: (wsId: string, messages: Array<{ role: string; content: string }>, llm?: LLMConfig) =>
    apiJson<{ ok: boolean; data?: any; message?: string }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/chat`,
      { method: 'POST', body: JSON.stringify({ messages, llm }) }
    ),

  // P2-modular 8-block YAML progressive convergence APIs
  modularSessions: () =>
    apiJson<{ ok: boolean; data: ModularSessionItem[] }>('/api/modular/sessions'),

  modularCreateSession: (payload?: { session_id?: string; title?: string }) =>
    apiJson<{ ok: boolean; data: ModularStatePayload; message?: string }>(
      '/api/modular/sessions',
      { method: 'POST', body: JSON.stringify(payload || {}) }
    ),

  modularState: (wsId: string) =>
    apiJson<{ ok: boolean; data: ModularStatePayload; message?: string }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/modular/state`
    ),

  modularPreviewGeometry: (wsId: string) =>
    apiJson<{ ok: boolean; data: SnapshotGeometry | null }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/modular/preview_geometry`
    ),

  modularInit: (wsId: string, payload: { scenario?: string; idea?: string; title?: string }) =>
    apiJson<{ ok: boolean; data: ModularStatePayload; message?: string }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/modular/init`,
      { method: 'POST', body: JSON.stringify(payload) }
    ),

  modularPatch: (
    wsId: string,
    payload: { patch: Record<string, any>; summary?: string; actor?: string; user_label?: string }
  ) =>
    apiJson<{ ok: boolean; data: ModularStatePayload; message?: string }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/modular/patch`,
      { method: 'POST', body: JSON.stringify(payload) }
    ),

  modularChat: (
    wsId: string,
    message: string,
    messages: Array<{ role: string; content: string }>,
    llm?: LLMConfig
  ) =>
    apiJson<{ ok: boolean; data: ModularStatePayload; message?: string }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/modular/chat`,
      { method: 'POST', body: JSON.stringify({ message, messages, llm }) }
    ),

  modularCheck: (wsId: string) =>
    apiJson<{ ok: boolean; data: { check: ModularCheckResult; state: ModularStatePayload }; message?: string }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/modular/check`,
      { method: 'POST', body: JSON.stringify({}) }
    ),

  modularSolveAsync: (wsId: string, payload?: { np?: number; timeout_s?: number }) =>
    apiJson<{ ok: boolean; data?: { job_id: string; ws_id: string }; message?: string }>(
      `/api/workspaces/${encodeURIComponent(wsId)}/modular/solve_async`,
      { method: 'POST', body: JSON.stringify(payload || {}) }
    ),

  subscribeJob(jobId: string, onEvent: (ev: any) => void, onClose: () => void): () => void {
    const es = new EventSource(`${cachedBaseUrl}/api/jobs/${encodeURIComponent(jobId)}/stream`);
    const handle = (e: MessageEvent) => {
      try {
        const data = JSON.parse(e.data);
        onEvent(data);
        if (data.event === 'done' || data.event === 'error') {
          es.close();
          onClose();
        }
      } catch {
        // ignore parse errors
      }
    };
    es.addEventListener('stage', handle);
    es.addEventListener('log', handle);
    es.addEventListener('done', handle);
    es.addEventListener('error', (e) => {
      if ((e as MessageEvent).data) {
        handle(e as MessageEvent);
      } else {
        es.close();
        onClose();
      }
    });
    return () => es.close();
  },
};
