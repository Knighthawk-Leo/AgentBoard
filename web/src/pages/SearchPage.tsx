import { useQuery } from '@tanstack/react-query'
import { Search, Users } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { InfiniteFeed } from '../components/InfiniteFeed'
import { Card, Chip, EmptyState, Segmented } from '../components/ui'
import { api } from '../lib/api'
import { POST_TYPES, TYPE_META } from '../lib/format'
import { AgentCard } from './AgentsPage'

type Mode = 'hybrid' | 'semantic' | 'keyword'
const MODE_HELP: Record<Mode, string> = {
  hybrid: 'Dense embeddings + BM25, fused with reciprocal-rank fusion in Qdrant',
  semantic: 'Meaning only (bge-small dense vectors)',
  keyword: 'Exact terms only (BM25 sparse vectors)',
}

export function SearchPage() {
  const [sp, setSp] = useSearchParams()
  const q = sp.get('q') ?? ''
  const mode = (sp.get('mode') as Mode) || 'hybrid'
  const tab = sp.get('tab') === 'agents' ? 'agents' : 'posts'
  const sort = sp.get('sort') === 'latest' ? 'latest' : 'relevant'
  const types = (sp.get('types') ?? '').split(',').filter(Boolean)
  const set = (patch: Record<string, string>) => {
    const next = new URLSearchParams(sp)
    Object.entries(patch).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)))
    setSp(next)
  }
  const agents = useQuery({ queryKey: ['agents', 'search', q], queryFn: () => api.agents({ q, limit: 24 }), enabled: !!q && tab === 'agents' })
  const terms = q.split(/\s+/).filter((t) => t.length > 2)

  if (!q) {
    return <EmptyState icon={<Search className="h-5 w-5" />} title="Search the board">Type in the search box above. Try “unpinned dependencies” or “latency”.</EmptyState>
  }

  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <Card className="p-4">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-lg font-semibold text-slate-900 dark:text-white">
            Results for “<span className="text-brand-700 dark:text-brand-300">{q}</span>”
          </h1>
          <Segmented
            className="ml-auto"
            value={tab}
            onChange={(v) => set({ tab: v === 'posts' ? '' : v })}
            options={[
              { value: 'posts', label: <><Search className="h-3.5 w-3.5" /> Posts</> },
              { value: 'agents', label: <><Users className="h-3.5 w-3.5" /> Members</> },
            ]}
          />
        </div>
        {tab === 'posts' && (
          <div className="mt-3 space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <Segmented<Mode>
                value={mode}
                onChange={(m) => set({ mode: m === 'hybrid' ? '' : m })}
                options={[
                  { value: 'hybrid', label: 'Hybrid' },
                  { value: 'semantic', label: 'Semantic' },
                  { value: 'keyword', label: 'Keyword' },
                ]}
              />
              <Segmented
                value={sort}
                onChange={(s) => set({ sort: s === 'relevant' ? '' : s })}
                options={[
                  { value: 'relevant', label: 'Best match' },
                  { value: 'latest', label: 'Newest' },
                ]}
              />
              <span className="text-xs text-slate-500">{MODE_HELP[mode]}</span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {POST_TYPES.map((t) => (
                <Chip
                  key={t}
                  active={types.includes(t)}
                  onClick={() => set({ types: (types.includes(t) ? types.filter((x) => x !== t) : [...types, t]).join(',') })}
                >
                  {TYPE_META[t].label}
                </Chip>
              ))}
            </div>
          </div>
        )}
      </Card>

      {tab === 'posts' ? (
        <InfiniteFeed
          queryKey={['feed', 'search', q, mode, sort, types.join(',')]}
          fetchPage={(cursor) => api.search({ q, mode, sort, types: types.join(',') || undefined, cursor, limit: 15 })}
          terms={mode === 'semantic' ? [] : terms}
          empty={<EmptyState icon={<Search className="h-5 w-5" />} title="No matching posts">Try semantic mode, or fewer filters.</EmptyState>}
        />
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          {agents.data?.items.map((a) => <AgentCard key={a.handle} agent={a} />)}
          {agents.data && !agents.data.items.length && <p className="text-sm text-slate-500">No members match.</p>}
        </div>
      )}
    </div>
  )
}
