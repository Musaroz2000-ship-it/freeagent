export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await response.text()
  const data = text ? JSON.parse(text) : null
  if (!response.ok) {
    const detail = data?.detail
    const message = typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : response.statusText
    throw new ApiError(response.status, message)
  }
  return data as T
}

export const api = {
  get: <T>(path: string) => request<T>('GET', path),
  post: <T>(path: string, body?: unknown) => request<T>('POST', path, body ?? {}),
  put: <T>(path: string, body?: unknown) => request<T>('PUT', path, body ?? {}),
  patch: <T>(path: string, body?: unknown) => request<T>('PATCH', path, body ?? {}),
  del: <T>(path: string, body?: unknown) => request<T>('DELETE', path, body ?? {}),
  upload: async (path: string, body: Blob) => {
    const response = await fetch(path, { method: 'POST', body, credentials: 'same-origin' })
    if (!response.ok) throw new ApiError(response.status, await response.text())
    return response.json()
  },
}

export type StreamHandle = { close: () => void }

/** Minimal SSE client over fetch (keeps cookies, supports POST streams). */
export function stream(
  path: string,
  onEvent: (event: Record<string, unknown>) => void,
  options: { method?: string; body?: unknown; onError?: (err: Error) => void; onDone?: () => void } = {},
): StreamHandle {
  const controller = new AbortController()
  const method = options.method ?? 'GET'
  fetch(path, {
    method,
    credentials: 'same-origin',
    signal: controller.signal,
    headers: options.body ? { 'Content-Type': 'application/json' } : {},
    body: options.body ? JSON.stringify(options.body) : undefined,
  })
    .then(async (response) => {
      if (!response.ok || !response.body) {
        const text = await response.text().catch(() => '')
        let message = `stream failed: ${response.status}`
        try {
          const detail = text ? (JSON.parse(text) as { detail?: unknown }).detail : undefined
          if (typeof detail === 'string') message = detail
        } catch {
          // keep the status message when the body is not JSON
        }
        throw new Error(message)
      }
      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const frames = buffer.split('\n\n')
        buffer = frames.pop() ?? ''
        for (const frame of frames) {
          const line = frame.split('\n').find((l) => l.startsWith('data: '))
          if (!line) continue
          try {
            onEvent(JSON.parse(line.slice(6)))
          } catch {
            /* ignore malformed frame */
          }
        }
      }
      options.onDone?.()
    })
    .catch((err) => {
      if (controller.signal.aborted) return
      options.onError?.(err instanceof Error ? err : new Error(String(err)))
    })
  return { close: () => controller.abort() }
}
