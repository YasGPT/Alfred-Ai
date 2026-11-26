export interface ChatResponse {
  session_id: string;
  reply: string;
  backend: string | null;
}

export interface HealthResponse {
  status: string;
  service: string;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status?: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

function authHeaders(token?: string): Record<string, string> {
  return token ? {Authorization: `Bearer ${token}`} : {};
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
      `Cannot reach backend at ${baseUrl}. Is it running and on the same Wi-Fi?`,
    );
  } finally {
    clearTimeout(timer);
  }
}

export async function sendChat(
  baseUrl: string,
  message: string,
  sessionId: string | null,
  token?: string,
  language?: string,
  timeoutMs = 120000,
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
      }),
      signal: controller.signal,
    });
    if (!res.ok) {
      let detail = `Request failed (${res.status})`;
      try {
        const body = await res.json();
        if (body?.detail) detail = String(body.detail);
      } catch {
        // non-JSON error body — keep generic detail
      }
      throw new ApiError(detail, res.status);
    }
    return (await res.json()) as ChatResponse;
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
