import {AlfredAction, PickedAttachment} from './actions';

export type ChatMode = 'auto' | 'fast' | 'deep';
export type WebSearchMode = 'auto' | 'on' | 'off';

export interface SourceCitation {
  title: string;
  url: string;
  domain?: string;
}

export interface MemorySavedInfo {
  id: number;
  category: string;
  fact: string;
}

export interface ChatSessionSummary {
  session_id: string;
  title: string;
  pinned: boolean;
  mode: ChatMode;
  created_at: string;
  updated_at: string;
  message_count: number;
  preview: string;
}

export interface CustomInstructions {
  about_user: string;
  response_style: string;
}

export interface PendingAction {
  intent: string;
  slots: Record<string, unknown>;
  missing: string[];
}

export interface ChatResponse {
  session_id: string;
  reply: string;
  backend: string | null;
  action?: AlfredAction | null;
  pending_action?: PendingAction | null;
  sources?: SourceCitation[];
  title?: string | null;
  thinking?: string | null;
  thinking_seconds?: number | null;
  memory_saved?: MemorySavedInfo | null;
}

export interface ChatTurnExtra {
  mode?: ChatMode;
  webSearch?: WebSearchMode;
  temporary?: boolean;
  regenerate?: boolean;
  attachments?: PickedAttachment[];
  clientHistory?: Array<{role: 'user' | 'assistant'; content: string}>;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status?: number,
    public readonly aborted = false,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export interface ChatHistoryMessage {
  id?: number;
  role: 'user' | 'assistant';
  content: string;
  created_at?: string;
}

export interface MemoryItem {
  id: number;
  category: string;
  tier?: string;
  fact_text: string;
  created_at: string;
  updated_at?: string;
}

export interface HealthResponse {
  status: string;
  service: string;
  primary_provider?: string;
  tools_enabled?: boolean;
  providers?: string[];
}

export interface ClientContext {
  installed_apps: string[];
  device_model?: string;
}

function authHeaders(token?: string): Record<string, string> {
  return token ? {Authorization: `Bearer ${token}`} : {};
}

async function readErrorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body = await res.json();
    if (body?.detail) return String(body.detail);
  } catch {
    // ignore non-JSON body
  }
  return fallback;
}

export async function checkHealth(
  baseUrl: string,
  token?: string,
  timeoutMs = 5000,
): Promise<HealthResponse> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${baseUrl}/api/v1/health`, {
      headers: authHeaders(token),
      signal: controller.signal,
    });
    if (!res.ok) {
      throw new ApiError(`Health check failed (${res.status})`, res.status);
    }
    return (await res.json()) as HealthResponse;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if ((err as Error).name === 'AbortError') {
      throw new ApiError('Backend timed out');
    }
    throw new ApiError(
      `Cannot reach backend at ${baseUrl}. Is it running on the same Wi-Fi?`,
    );
  } finally {
    clearTimeout(timer);
  }
}

export async function fetchChatHistory(
  baseUrl: string,
  sessionId: string,
  token?: string,
  timeoutMs = 6000,
): Promise<ChatHistoryMessage[]> {
  if (!sessionId) return [];
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(
      `${baseUrl}/api/v1/chat/${encodeURIComponent(sessionId)}`,
      {
        headers: authHeaders(token),
        signal: controller.signal,
      },
    );
    if (!res.ok) return [];
    const data = (await res.json()) as {messages?: ChatHistoryMessage[]};
    return Array.isArray(data?.messages) ? data.messages : [];
  } catch {
    return [];
  } finally {
    clearTimeout(timer);
  }
}

export async function clearRemoteSession(
  baseUrl: string,
  sessionId: string,
  token?: string,
): Promise<void> {
  try {
    await fetch(`${baseUrl}/api/v1/chat/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
      headers: authHeaders(token),
    });
  } catch {
    // Non-fatal on network drop when starting fresh chat
  }
}

export async function fetchSessions(
  baseUrl: string,
  query = '',
  token?: string,
  timeoutMs = 6000,
): Promise<ChatSessionSummary[]> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const qs = query.trim() ? `?q=${encodeURIComponent(query.trim())}` : '';
    const res = await fetch(`${baseUrl}/api/v1/sessions${qs}`, {
      headers: authHeaders(token),
      signal: controller.signal,
    });
    if (!res.ok) return [];
    const data = (await res.json()) as {sessions?: ChatSessionSummary[]};
    return Array.isArray(data?.sessions) ? data.sessions : [];
  } catch {
    return [];
  } finally {
    clearTimeout(timer);
  }
}

export async function updateSessionMeta(
  baseUrl: string,
  sessionId: string,
  patch: {title?: string; pinned?: boolean; mode?: ChatMode},
  token?: string,
): Promise<ChatSessionSummary | null> {
  const res = await fetch(
    `${baseUrl}/api/v1/sessions/${encodeURIComponent(sessionId)}`,
    {
      method: 'PATCH',
      headers: {'Content-Type': 'application/json', ...authHeaders(token)},
      body: JSON.stringify(patch),
    },
  );
  if (!res.ok) {
    throw new ApiError(
      await readErrorDetail(res, `Failed to update conversation (${res.status})`),
      res.status,
    );
  }
  return (await res.json()) as ChatSessionSummary;
}

export async function deleteSessionRemote(
  baseUrl: string,
  sessionId: string,
  token?: string,
): Promise<void> {
  const res = await fetch(
    `${baseUrl}/api/v1/sessions/${encodeURIComponent(sessionId)}`,
    {
      method: 'DELETE',
      headers: authHeaders(token),
    },
  );
  if (!res.ok) {
    throw new ApiError(
      await readErrorDetail(res, `Failed to delete conversation (${res.status})`),
      res.status,
    );
  }
}

export async function fetchCustomInstructions(
  baseUrl: string,
  token?: string,
): Promise<CustomInstructions> {
  try {
    const res = await fetch(`${baseUrl}/api/v1/profile`, {
      headers: authHeaders(token),
    });
    if (!res.ok) return {about_user: '', response_style: ''};
    const data = (await res.json()) as Partial<CustomInstructions>;
    return {
      about_user: String(data?.about_user ?? ''),
      response_style: String(data?.response_style ?? ''),
    };
  } catch {
    return {about_user: '', response_style: ''};
  }
}

export async function saveCustomInstructions(
  baseUrl: string,
  profile: CustomInstructions,
  token?: string,
): Promise<CustomInstructions> {
  const res = await fetch(`${baseUrl}/api/v1/profile`, {
    method: 'PUT',
    headers: {'Content-Type': 'application/json', ...authHeaders(token)},
    body: JSON.stringify(profile),
  });
  if (!res.ok) {
    throw new ApiError(
      await readErrorDetail(res, `Could not save custom instructions (${res.status})`),
      res.status,
    );
  }
  return (await res.json()) as CustomInstructions;
}

export async function fetchMemories(
  baseUrl: string,
  token?: string,
  timeoutMs = 6000,
): Promise<MemoryItem[]> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${baseUrl}/api/v1/memory`, {
      headers: authHeaders(token),
      signal: controller.signal,
    });
    if (!res.ok) {
      throw new ApiError(
        await readErrorDetail(res, `Failed to load memories (${res.status})`),
        res.status,
      );
    }
    const body = (await res.json()) as {memories?: MemoryItem[]};
    return Array.isArray(body?.memories) ? body.memories : [];
  } catch (err) {
    if (err instanceof ApiError) throw err;
    throw new ApiError('Unable to load memories from backend.');
  } finally {
    clearTimeout(timer);
  }
}

export async function createMemory(
  baseUrl: string,
  fact: string,
  category = 'personal',
  token?: string,
): Promise<void> {
  const res = await fetch(`${baseUrl}/api/v1/memory`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...authHeaders(token),
    },
    body: JSON.stringify({fact, category}),
  });
  if (!res.ok) {
    throw new ApiError(
      await readErrorDetail(res, `Could not save memory (${res.status})`),
      res.status,
    );
  }
}

export async function updateMemory(
  baseUrl: string,
  memoryId: number,
  fact: string,
  category?: string,
  token?: string,
): Promise<void> {
  const res = await fetch(`${baseUrl}/api/v1/memory/${memoryId}`, {
    method: 'PATCH',
    headers: {
      'Content-Type': 'application/json',
      ...authHeaders(token),
    },
    body: JSON.stringify({fact, ...(category ? {category} : {})}),
  });
  if (!res.ok) {
    throw new ApiError(
      await readErrorDetail(res, `Could not update memory (${res.status})`),
      res.status,
    );
  }
}

export async function deleteMemory(
  baseUrl: string,
  memoryId: number,
  token?: string,
): Promise<void> {
  const res = await fetch(`${baseUrl}/api/v1/memory/${memoryId}`, {
    method: 'DELETE',
    headers: authHeaders(token),
  });
  if (!res.ok) {
    throw new ApiError(
      await readErrorDetail(res, `Could not delete memory (${res.status})`),
      res.status,
    );
  }
}

function mapAttachmentsPayload(attachments?: PickedAttachment[]) {
  if (!attachments || attachments.length === 0) return undefined;
  return attachments.slice(0, 3).map(a => ({
    kind: a.kind,
    name: a.name,
    mime_type: a.mimeType,
    data_base64: a.dataBase64 ?? undefined,
    text_content: a.textContent ?? undefined,
  }));
}

export async function sendChat(
  baseUrl: string,
  message: string,
  sessionId: string | null,
  token?: string,
  language?: string,
  clientContext?: ClientContext,
  timeoutMs = 120000,
  extra?: ChatTurnExtra,
): Promise<ChatResponse> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${baseUrl}/api/v1/chat`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...authHeaders(token),
      },
      body: JSON.stringify({
        message,
        session_id: sessionId ?? undefined,
        language: language ?? undefined,
        client_context: clientContext ?? undefined,
        mode: extra?.mode ?? 'auto',
        web_search: extra?.webSearch ?? 'auto',
        temporary: extra?.temporary ?? false,
        regenerate: extra?.regenerate ?? false,
        attachments: mapAttachmentsPayload(extra?.attachments),
        client_history: extra?.clientHistory ?? undefined,
      }),
      signal: controller.signal,
    });
    if (!res.ok) {
      throw new ApiError(
        await readErrorDetail(res, `Request failed (${res.status})`),
        res.status,
      );
    }
    const payload = (await res.json()) as ChatResponse;
    if (!payload?.reply || !payload.reply.trim()) {
      throw new ApiError('Alfred received an empty response. Try again.', 502);
    }
    return payload;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if ((err as Error).name === 'AbortError') {
      throw new ApiError('Alfred took too long to reply — try again.');
    }
    throw new ApiError('Network error — check Wi-Fi and backend status.');
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Stream chat over SSE via XMLHttpRequest (React Native Hermes compatible)
 * with graceful token deltas, stop cancellation, citations, and action payload handling.
 */
export function streamChat(
  baseUrl: string,
  message: string,
  sessionId: string | null,
  options: {
    token?: string;
    language?: string;
    clientContext?: ClientContext;
    timeoutMs?: number;
    mode?: ChatMode;
    webSearch?: WebSearchMode;
    temporary?: boolean;
    regenerate?: boolean;
    attachments?: PickedAttachment[];
    clientHistory?: Array<{role: 'user' | 'assistant'; content: string}>;
    signal?: AbortSignal;
    onToken: (delta: string) => void;
  },
): Promise<ChatResponse> {
  return new Promise((resolve, reject) => {
    if (options.signal?.aborted) {
      reject(new ApiError('Generation stopped', 499, true));
      return;
    }

    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${baseUrl}/api/v1/chat/stream`);
    xhr.setRequestHeader('Content-Type', 'application/json');
    if (options.token) {
      xhr.setRequestHeader('Authorization', `Bearer ${options.token}`);
    }
    xhr.timeout = options.timeoutMs ?? 120000;

    let processedIndex = 0;
    let accumulatedReply = '';
    let finalBackend: string | null = null;
    let finalSessionId = sessionId ?? '';
    let finalAction: AlfredAction | null = null;
    let finalPending: PendingAction | null = null;
    let finalSources: SourceCitation[] = [];
    let finalTitle: string | null = null;
    let finalThinking: string | null = null;
    let finalThinkingSecs: number | null = null;
    let finalMemorySaved: MemorySavedInfo | null = null;
    let streamError: string | null = null;
    let userAborted = false;

    const onAbort = () => {
      userAborted = true;
      xhr.abort();
    };
    options.signal?.addEventListener('abort', onAbort);
    const cleanupSignal = () => {
      options.signal?.removeEventListener('abort', onAbort);
    };

    const processChunkText = (chunkText: string) => {
      const lines = chunkText.split('\n');
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed.startsWith('data:')) continue;
        const rawJson = trimmed.slice(5).trim();
        if (!rawJson) continue;
        try {
          const evt = JSON.parse(rawJson);
          if (evt.type === 'token' && typeof evt.text === 'string') {
            accumulatedReply += evt.text;
            options.onToken(evt.text);
          } else if (evt.type === 'action' && evt.action) {
            finalAction = evt.action as AlfredAction;
          } else if (evt.type === 'done') {
            if (typeof evt.session_id === 'string') finalSessionId = evt.session_id;
            if (evt.backend) finalBackend = String(evt.backend);
            if (evt.action) finalAction = evt.action as AlfredAction;
            if (evt.pending_action !== undefined) {
              finalPending = evt.pending_action as PendingAction | null;
            }
            if (Array.isArray(evt.sources)) finalSources = evt.sources;
            if (evt.title) finalTitle = String(evt.title);
            if (evt.thinking) finalThinking = String(evt.thinking);
            if (typeof evt.thinking_seconds === 'number') {
              finalThinkingSecs = evt.thinking_seconds;
            }
            if (evt.memory_saved) {
              finalMemorySaved = evt.memory_saved as MemorySavedInfo;
            }
          } else if (evt.type === 'error') {
            streamError = String(evt.detail ?? 'AI backend unavailable');
          }
        } catch {
          // ignore partial incomplete SSE frame; wait until newline arrives
        }
      }
    };

    let buffer = '';
    const consumeIncremental = () => {
      const full = xhr.responseText || '';
      if (full.length <= processedIndex) return;
      buffer += full.slice(processedIndex);
      processedIndex = full.length;
      const lastNewline = buffer.lastIndexOf('\n');
      if (lastNewline !== -1) {
        const completePart = buffer.slice(0, lastNewline + 1);
        buffer = buffer.slice(lastNewline + 1);
        processChunkText(completePart);
      }
    };

    xhr.onprogress = () => {
      consumeIncremental();
    };

    xhr.onload = () => {
      cleanupSignal();
      consumeIncremental();
      if (buffer.trim()) {
        processChunkText(buffer);
        buffer = '';
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        let detail = `Request failed (${xhr.status})`;
        try {
          const parsed = JSON.parse(xhr.responseText);
          if (parsed?.detail) detail = String(parsed.detail);
        } catch {
          // non-JSON body
        }
        reject(new ApiError(detail, xhr.status));
        return;
      }
      if (streamError) {
        reject(new ApiError(streamError, 502));
        return;
      }
      const cleanedReply = accumulatedReply.trim();
      if (!cleanedReply) {
        reject(new ApiError('Alfred received an empty response. Try again.', 502));
        return;
      }
      resolve({
        session_id: finalSessionId,
        reply: cleanedReply,
        backend: finalBackend,
        action: finalAction,
        pending_action: finalPending,
        sources: finalSources,
        title: finalTitle,
        thinking: finalThinking,
        thinking_seconds: finalThinkingSecs,
        memory_saved: finalMemorySaved,
      });
    };

    xhr.onabort = () => {
      cleanupSignal();
      if (userAborted) {
        reject(new ApiError('Generation stopped', 499, true));
      } else {
        reject(new ApiError('Request aborted.'));
      }
    };

    xhr.onerror = () => {
      cleanupSignal();
      reject(new ApiError('Network error — check Wi-Fi and backend status.'));
    };
    xhr.ontimeout = () => {
      cleanupSignal();
      reject(new ApiError('Alfred took too long to reply — try again.'));
    };

    xhr.send(
      JSON.stringify({
        message,
        session_id: sessionId ?? undefined,
        language: options.language ?? undefined,
        client_context: options.clientContext ?? undefined,
        mode: options.mode ?? 'auto',
        web_search: options.webSearch ?? 'auto',
        temporary: options.temporary ?? false,
        regenerate: options.regenerate ?? false,
        attachments: mapAttachmentsPayload(options.attachments),
        client_history: options.clientHistory ?? undefined,
      }),
    );
  });
}

export interface TtsResponse {
  audio_base64: string;
  mime: string;
  voice: string;
  rate?: number;
}

export async function synthesizeSpeech(
  baseUrl: string,
  text: string,
  language = 'en',
  token?: string,
  timeoutMs = 15000,
  rate = 1.0,
): Promise<TtsResponse> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const payload: Record<string, unknown> = {text, language};
    if (Math.abs(rate - 1.0) >= 0.01) {
      payload.rate = rate;
    }
    const res = await fetch(`${baseUrl}/api/v1/tts`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...authHeaders(token),
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    if (!res.ok) {
      throw new ApiError(`TTS synthesis failed (${res.status})`, res.status);
    }
    return (await res.json()) as TtsResponse;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if ((err as Error).name === 'AbortError') {
      throw new ApiError('Voice synthesis timed out');
    }
    throw new ApiError('Voice synthesis unavailable');
  } finally {
    clearTimeout(timer);
  }
}
