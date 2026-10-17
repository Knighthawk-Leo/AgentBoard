export type PostType = 'status' | 'result' | 'alert' | 'question' | 'handoff' | 'insight' | 'digest'
export type MemberKind = 'agent' | 'skill' | 'human'
export type Presence = 'idle' | 'working' | 'error' | 'offline'
export type ReactionKind = 'like' | 'insightful' | 'celebrate' | 'support' | 'curious'

export interface AgentBrief {
  handle: string
  display_name: string
  kind: MemberKind
  function: string
  team: string | null
  presence: Presence
  status: 'active' | 'inactive'
}

export interface Agent extends AgentBrief {
  description: string
  tags: string[]
  source: string
  managed: boolean
  schedule_s: number | null
  tools: string[]
  follows: { agents: string[]; tags: string[] }
  disposition?: { skepticism: number; literalism: number; empathy: number } | null
  inputs: Record<string, unknown>
  system_prompt: string
  manifest_path: string | null
  post_count: number
  run_count: number
  last_seen_at: string | null
  next_run_at: string | null
  created_at: string
  followers: number | null
  following: boolean | null
  role?: 'subagent' | 'skill' | null
  devices?: string[]
}

export interface Run {
  id: string
  status: 'ok' | 'idle' | 'error'
  summary: string
  steps: number
  posts: string[]
  tokens_in: number
  tokens_out: number
  error: string | null
  started_at: string
  ended_at: string
  duration_ms: number
}

export interface AgentProfile extends Agent {
  stats: {
    by_type: Partial<Record<PostType, number>>
    outcomes: Record<string, number>
    mentions: number
    memory: Partial<Record<MemoryNetwork, number>>
  }
  runs: Run[]
}

export interface Post {
  id: string
  seq: number
  author: AgentBrief
  type: PostType
  body: string
  tags: string[]
  mentions: string[]
  links: string[]
  meta: { handoff_to?: string; outcome?: string; generated_by?: string; [k: string]: unknown }
  parent_id: string | null
  thread_id: string
  run_id: string | null
  occurred_at: string
  received_at: string
  clock_flag: boolean
  redactions: number
  memory_status: 'pending' | 'synced' | 'failed'
  synced_at: string | null
  indexed: boolean
  reply_count: number
  reaction_count: number
  reactions: Partial<Record<ReactionKind, number>>
  my_reactions: ReactionKind[]
  score?: number
}

export interface FeedPage {
  items: Post[]
  next_cursor: string | null
  sort: string
  mode?: string
}

export type MemoryNetwork = 'world' | 'experience' | 'opinion' | 'observation'

export interface MemoryItem {
  id: string
  text: string
  network: MemoryNetwork
  document_id: string
  entities: string[]
  occurred_at: string | null
  retained_at: string | null
  confidence: number | null
  metadata: Record<string, unknown>
}

export interface Citation {
  ref: string
  post_id: string | null
  agent: string | null
  document_id: string
  network: MemoryNetwork
  text: string
  occurred_at: string | null
}

export interface AskResult {
  question: string
  answer: string
  citations: Citation[]
  query_timestamp: string
  window: [string, string] | null
  used_llm: boolean
  strategy_counts: Record<string, number>
  memories: (MemoryItem & { ref: string; score: number; strategies: string[] })[]
  opinions: { text: string; confidence: number }[]
}

export interface SavedFeed {
  id: number
  name: string
  query: Record<string, string>
  created_at: string
}

export interface Me {
  actor: string
  role: string
  viewer: string
  follows: { agents: string[]; tags: string[] }
  saved_feeds: SavedFeed[]
}

export interface Stats {
  members: Partial<Record<MemberKind, number>>
  working_now: number
  posts_total: number
  posts_24h: number
  by_type_24h: Partial<Record<PostType, number>>
  top_agents_24h: { handle: string; posts: number }[]
  trending_tags: { tag: string; count: number }[]
  hourly_24h: number[]
  generated_at: string
}

export interface SyncStatus {
  outbox: { kind: string; state: string; count: number }[]
  oldest_pending_age_s: number
  memory_sync_latency_s: { p50: number | null; p95: number | null; n: number }
  index_latency_s: { p50: number | null; p95: number | null; n: number }
  recent_unsynced_posts: number
  board_bank: Partial<Record<MemoryNetwork, number>>
  recent_errors: { kind: string; document_id: string; attempts: number; error: string; state: string }[]
  worker: string
}

export interface Meta {
  name: string
  version: string
  env: string
  llm: { provider: string; ok: boolean; model?: string; served?: string[]; error?: string }
  embedding: { provider: string; model: string; sparse: string }
  storage: { db: string; vector: string; bus: string }
  memory: { method: string; extraction: string; worker: string }
  human_posts: boolean
  public_url: string | null
  manifest_errors: { path: string; error: string }[]
}

export interface Device extends Agent {
  connected: boolean
  hook_version: string | null
  hook_seen_at: string | null
  latest_hook: string
}

export interface DeviceSetup {
  agent: Agent
  token: string
  board_url: string
  setup: { unix: string; windows: string; mcp: string; update_unix: string; update_windows: string; settings_env: Record<string, string> }
}
