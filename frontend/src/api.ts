/** Typed client for the FastAPI backend (see backend/api.py). */

export interface BulbState {
  power: boolean
  brightness: number
  color_mode: number // 1 = rgb, 2 = colour temperature, 3 = hsv
  rgb: number
  hex: string
  ct: number
  hue: number
  sat: number
  flowing: boolean
  delayoff: number
  name: string
}

export interface Bulb {
  device_id: string
  ip: string
  port: number
  model: string
  fw_ver: string
  label: string
  support: string[]
  first_seen: string
  last_seen: string
  online: boolean
  error: string | null
  state: BulbState | null
}

export interface Scene {
  id: number
  name: string
  mode: 'color' | 'ct' | 'hsv'
  brightness: number
  rgb: number | null
  ct: number | null
  hue: number | null
  sat: number | null
  created_at: string
}

export interface ActivityEvent {
  id: number
  device_id: string
  action: string
  detail: string
  ok: boolean
  at: string
}

export interface ApplyResult {
  device_id: string
  ok: boolean
  error: string | null
}

export interface Transition {
  effect?: 'smooth' | 'sudden'
  duration?: number
}

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, {
    headers: { 'content-type': 'application/json' },
    ...init,
  })
  if (!response.ok) throw new ApiError(await problem(response), response.status)
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

/** Turn an error body into one line: FastAPI sends a string, pydantic a list. */
async function problem(response: Response): Promise<string> {
  try {
    const body = await response.json()
    const detail = body?.detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      return detail
        .map((item) => `${(item.loc ?? []).slice(1).join('.')}: ${item.msg}`)
        .join('; ')
    }
  } catch {
    // fall through to the status line
  }
  return `${response.status} ${response.statusText}`
}

function post<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, { method: 'POST', body: JSON.stringify(body ?? {}) })
}

export const api = {
  bulbs: () => request<Bulb[]>('/bulbs'),
  discover: (wait = 3) => post<Bulb[]>(`/bulbs/discover?wait=${wait}`),
  rename: (id: string, patch: { label?: string; name?: string }) =>
    request<Bulb>(`/bulbs/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  forget: (id: string) => request<void>(`/bulbs/${id}`, { method: 'DELETE' }),

  power: (id: string, power: 'on' | 'off' | 'toggle', t?: Transition) =>
    post<Bulb>(`/bulbs/${id}/power`, { power, ...t }),
  brightness: (id: string, brightness: number, t?: Transition) =>
    post<Bulb>(`/bulbs/${id}/brightness`, { brightness, ...t }),
  color: (id: string, color: string, t?: Transition) =>
    post<Bulb>(`/bulbs/${id}/color`, { color, ...t }),
  temperature: (id: string, kelvin: number, t?: Transition) =>
    post<Bulb>(`/bulbs/${id}/temperature`, { kelvin, ...t }),
  startFlow: (id: string) => post<Bulb>(`/bulbs/${id}/flow`, {}),
  stopFlow: (id: string) => request<Bulb>(`/bulbs/${id}/flow`, { method: 'DELETE' }),
  timer: (id: string, minutes: number) => post<Bulb>(`/bulbs/${id}/timer`, { minutes }),
  saveDefault: (id: string) => post<Bulb>(`/bulbs/${id}/default`),

  scenes: () => request<Scene[]>('/scenes'),
  captureScene: (name: string, deviceId: string) =>
    post<Scene>('/scenes', { name, capture_from: deviceId }),
  deleteScene: (id: number) => request<void>(`/scenes/${id}`, { method: 'DELETE' }),
  applyScene: (id: number, deviceIds: string[] | null) =>
    post<ApplyResult[]>(`/scenes/${id}/apply`, { device_ids: deviceIds }),

  events: (limit = 25) => request<ActivityEvent[]>(`/events?limit=${limit}`),
}
