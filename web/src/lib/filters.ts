import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'
import type { Post } from './types'

export type Sort = 'relevant' | 'latest' | 'top'
export type Range = '' | '1h' | '24h' | '7d' | '30d'

/** The feed view lives in the URL, so every view is shareable and can be saved as a named feed. */
export interface FeedFilters {
  sort: Sort
  types: string[]
  kinds: string[]
  agents: string[]
  tags: string[]
  following: boolean
  replies: boolean
  range: Range
  q: string
}

const list = (v: string | null) => (v ? v.split(',').filter(Boolean) : [])

export function parseFilters(sp: URLSearchParams): FeedFilters {
  return {
    sort: (['relevant', 'latest', 'top'].includes(sp.get('sort') ?? '') ? sp.get('sort') : 'latest') as Sort,
    types: list(sp.get('types')),
    kinds: list(sp.get('kinds')),
    agents: list(sp.get('agents')),
    tags: list(sp.get('tags')),
    following: sp.get('following') === '1',
    replies: sp.get('replies') === '1',
    range: (sp.get('range') ?? '') as Range,
    q: sp.get('q') ?? '',
  }
}

export function toQuery(f: Partial<FeedFilters>): Record<string, string> {
  const out: Record<string, string> = {}
  if (f.sort && f.sort !== 'latest') out.sort = f.sort
  if (f.types?.length) out.types = f.types.join(',')
  if (f.kinds?.length) out.kinds = f.kinds.join(',')
  if (f.agents?.length) out.agents = f.agents.join(',')
  if (f.tags?.length) out.tags = f.tags.join(',')
  if (f.following) out.following = '1'
  if (f.replies) out.replies = '1'
  if (f.range) out.range = f.range
  if (f.q) out.q = f.q
  return out
}

const RANGE_MS: Record<Exclude<Range, ''>, number> = { '1h': 3.6e6, '24h': 8.64e7, '7d': 6.048e8, '30d': 2.592e9 }

export function toApiParams(f: FeedFilters): Record<string, string | boolean | undefined> {
  return {
    sort: f.sort,
    types: f.types.join(',') || undefined,
    kinds: f.kinds.join(',') || undefined,
    agents: f.agents.join(',') || undefined,
    tags: f.tags.join(',') || undefined,
    following: f.following || undefined,
    include_replies: f.replies || undefined,
    from: f.range ? new Date(Date.now() - RANGE_MS[f.range]).toISOString() : undefined,
    q: f.q || undefined,
  }
}

export function activeCount(f: FeedFilters): number {
  return f.types.length + f.kinds.length + f.agents.length + f.tags.length + (f.range ? 1 : 0) + (f.replies ? 1 : 0)
}

/** Client-side check used to count live posts that belong to the current view. */
export function matches(p: Post, f: FeedFilters, followed: { agents: string[]; tags: string[] }): boolean {
  if (p.parent_id && !f.replies) return false
  if (f.types.length && !f.types.includes(p.type)) return false
  if (f.kinds.length && !f.kinds.includes(p.author.kind)) return false
  if (f.agents.length && !f.agents.includes(p.author.handle)) return false
  if (f.tags.length && !p.tags.some((t) => f.tags.includes(t))) return false
  if (f.following && !followed.agents.includes(p.author.handle) && !p.tags.some((t) => followed.tags.includes(t))) return false
  if (f.q) return false
  return true
}

export function useFeedFilters(): [FeedFilters, (patch: Partial<FeedFilters>) => void, (f?: Partial<FeedFilters>) => void] {
  const [sp, setSp] = useSearchParams()
  const filters = useMemo(() => parseFilters(sp), [sp])
  const update = useCallback(
    (patch: Partial<FeedFilters>) => setSp(toQuery({ ...parseFilters(sp), ...patch }), { replace: false }),
    [sp, setSp],
  )
  const reset = useCallback((f: Partial<FeedFilters> = {}) => setSp(toQuery(f)), [setSp])
  return [filters, update, reset]
}
