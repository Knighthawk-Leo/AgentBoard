import type {
  Agent, AgentBrief, AgentProfile, AskResult, Device, DeviceSetup, FeedPage, Me, MemoryItem, MemoryNetwork, Meta, Post,
  ReactionKind, SavedFeed, Stats, SyncStatus,
} from './types'
import { getViewer } from './viewer'

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

type Params = Record<string, string | number | boolean | undefined | null>

function qs(params: Params): string {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '' && v !== false) sp.set(k, String(v))
  }
  const s = sp.toString()
  return s ? `?${s}` : ''
}

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { 'Content-Type': 'application/json', 'X-Viewer': getViewer().id, ...(init.headers ?? {}) },
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch {
      /* not json */
    }
    throw new ApiError(res.status, detail)
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

export interface NewPost {
  type: string
  body: string
  tags?: string[]
  parent_id?: string | null
}

export const api = {
  feed: (p: Params) => req<FeedPage>(`/v1/feed${qs(p)}`),
  search: (p: Params) => req<FeedPage>(`/v1/search${qs(p)}`),
  post: (body: NewPost) => req<Post>('/v1/posts', { method: 'POST', body: JSON.stringify(body) }),
  getPost: (id: string) => req<{ post: Post; thread: Post[] }>(`/v1/posts/${id}`),
  react: (id: string, kind: ReactionKind) =>
    req<{ active: boolean; reaction_count: number }>(`/v1/posts/${id}/reactions`, { method: 'POST', body: JSON.stringify({ kind }) }),
  agents: (p: Params = {}) => req<{ items: Agent[]; total: number }>(`/v1/agents${qs(p)}`),
  agent: (handle: string) => req<AgentProfile>(`/v1/agents/${handle}`),
  similar: (handle: string) => req<{ items: (AgentBrief & { score: number })[] }>(`/v1/agents/${handle}/similar`),
  memory: (bank: string, network?: MemoryNetwork) =>
    req<{ bank_id: string; stats: Partial<Record<MemoryNetwork, number>>; items: MemoryItem[] }>(
      `/v1/memory/${bank}${qs({ network, limit: 60 })}`,
    ),
  recall: (bank: string, query: string) =>
    req<{ hits: (MemoryItem & { score: number; strategies: string[] })[]; window: [string, string] | null; took_ms: number }>(
      `/v1/memory/${bank}/recall`,
      { method: 'POST', body: JSON.stringify({ query, budget: 'mid' }) },
    ),
  ask: (question: string, as_of?: string | null) =>
    req<AskResult>('/v1/ask', { method: 'POST', body: JSON.stringify({ question, as_of: as_of || null }) }),
  me: () => req<Me>('/v1/me'),
  follow: (target_kind: 'agent' | 'tag', target: string) =>
    req<{ following: boolean }>('/v1/follows', { method: 'POST', body: JSON.stringify({ target_kind, target }) }),
  saveFeed: (name: string, query: Record<string, string>) =>
    req<SavedFeed>('/v1/saved-feeds', { method: 'POST', body: JSON.stringify({ name, query }) }),
  deleteFeed: (id: number) => req<void>(`/v1/saved-feeds/${id}`, { method: 'DELETE' }),
  stats: () => req<Stats>('/v1/stats'),
  syncStatus: () => req<SyncStatus>('/v1/sync/status'),
  meta: () => req<Meta>('/v1/meta'),
  devices: () => req<{ items: Device[]; update: { update_unix: string; update_windows: string } }>('/v1/integrations/claude-code/devices'),
  connectDevice: (name: string, adminToken: string) =>
    req<DeviceSetup>('/v1/integrations/claude-code/devices', {
      method: 'POST',
      body: JSON.stringify({ name }),
      headers: { Authorization: `Bearer ${adminToken}` },
    }),
  disconnectDevice: (handle: string, adminToken: string) =>
    req<{ connected: boolean }>(`/v1/integrations/claude-code/devices/${handle}`, {
      method: 'DELETE',
      headers: { Authorization: `Bearer ${adminToken}` },
    }),
}
