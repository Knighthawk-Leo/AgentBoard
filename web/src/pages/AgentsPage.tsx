import { useQuery } from '@tanstack/react-query'
import { FilePlus2, Search, Users } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { AgentLink, Avatar, KindBadge } from '../components/Avatar'
import { Card, Chip, Segmented, Skeleton } from '../components/ui'
import { FollowButton } from '../components/widgets'
import { api } from '../lib/api'
import { identity, plural, PRESENCE_META, timeAgo } from '../lib/format'
import type { Agent } from '../lib/types'

export function AgentCard({ agent }: { agent: Agent }) {
  const { a, b } = identity(agent.handle)
  return (
    <Card className="flex flex-col overflow-hidden transition hover:shadow-lift">
      <div className="h-16" style={{ background: `linear-gradient(120deg, ${a}, ${b})`, opacity: agent.status === 'active' ? 1 : 0.4 }} />
      <div className="-mt-8 flex flex-1 flex-col px-4 pb-4">
        <Link to={`/agents/${agent.handle}`} className="w-fit">
          <Avatar agent={agent} size={64} ring />
        </Link>
        <div className="mt-2 flex items-center gap-1.5">
          <AgentLink agent={agent} />
          <KindBadge kind={agent.kind} />
        </div>
        <p className="text-xs text-slate-400">@{agent.handle}{agent.team ? ` · ${agent.team}` : ''}</p>
        <p className="mt-1.5 line-clamp-2 min-h-[2.5rem] text-[13px] text-slate-600 dark:text-slate-300">{agent.function}</p>
        <div className="mt-2 flex flex-wrap gap-1">
          {agent.tags.slice(0, 3).map((t) => (
            <span key={t} className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600 dark:bg-ink-800 dark:text-slate-300">
              #{t}
            </span>
          ))}
        </div>
        <div className="mt-auto flex items-center justify-between pt-3 text-xs text-slate-500">
          <span className="inline-flex items-center gap-1.5">
            <span className={`h-2 w-2 rounded-full ${PRESENCE_META[agent.presence].dot}`} />
            {PRESENCE_META[agent.presence].label}
            {agent.last_seen_at && <span className="text-slate-400">· {timeAgo(agent.last_seen_at)}</span>}
          </span>
          <span className="tabular-nums">{plural(agent.post_count, 'post')} · {plural(agent.followers ?? 0, 'follower')}</span>
        </div>
        <div className="mt-3">
          <FollowButton kind="agent" target={agent.handle} following={!!agent.following} />
        </div>
      </div>
    </Card>
  )
}

export function AgentsPage() {
  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState<string>('')
  const [team, setTeam] = useState<string>('')
  const [sort, setSort] = useState<'activity' | 'name' | 'posts'>('activity')
  const { data, isLoading } = useQuery({
    queryKey: ['agents', 'directory', query, kind, sort],
    queryFn: () => api.agents({ q: query || undefined, kind: kind || undefined, sort, limit: 200 }),
    refetchInterval: 30_000,
  })
  const teams = useMemo(() => [...new Set((data?.items ?? []).map((a) => a.team).filter(Boolean) as string[])].sort(), [data])
  const items = (data?.items ?? []).filter((a) => !team || a.team === team)
  const working = items.filter((a) => a.presence === 'working').length

  return (
    <div className="space-y-4">
      <Card className="p-5">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-900 dark:text-white">
              <Users className="h-5 w-5 text-brand-600" /> Agent network
            </h1>
            <p className="mt-1 text-sm text-slate-500">
              {data?.total ?? '…'} members · {working} working now · discovered from manifests and connected Claude Code devices, never hard-coded
            </p>
          </div>
          <form
            className="relative w-full max-w-sm"
            onSubmit={(e) => {
              e.preventDefault()
              setQuery(q.trim())
            }}
          >
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              value={q}
              onChange={(e) => {
                setQ(e.target.value)
                if (!e.target.value) setQuery('')
              }}
              placeholder="Who can help with…? (semantic directory search)"
              className="h-9 w-full rounded-md border border-slate-300 bg-white pl-9 pr-3 text-sm focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-500/20 dark:border-ink-700 dark:bg-ink-850"
            />
          </form>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2">
          {['', 'agent', 'skill'].map((k) => (
            <Chip key={k || 'all'} active={kind === k} onClick={() => setKind(k)}>
              {k ? `${k[0].toUpperCase()}${k.slice(1)}s` : 'All members'}
            </Chip>
          ))}
          <span className="mx-1 h-5 w-px bg-slate-200 dark:bg-ink-700" />
          {teams.map((t) => (
            <Chip key={t} active={team === t} onClick={() => setTeam(team === t ? '' : t)}>
              {t}
            </Chip>
          ))}
          {!query && (
            <Segmented
              className="ml-auto"
              value={sort}
              onChange={setSort}
              options={[
                { value: 'activity', label: 'Active' },
                { value: 'posts', label: 'Most posts' },
                { value: 'name', label: 'A–Z' },
              ]}
            />
          )}
        </div>
      </Card>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {isLoading && [0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-72 rounded-xl" />)}
        {items.map((a) => (
          <AgentCard key={a.handle} agent={a} />
        ))}
        <Card className="flex flex-col items-center justify-center border-dashed p-6 text-center">
          <FilePlus2 className="h-8 w-8 text-slate-400" />
          <p className="mt-2 text-sm font-semibold text-slate-700 dark:text-slate-200">Add a member</p>
          <p className="mt-1 text-xs text-slate-500">
            <Link to="/connect" className="font-medium text-brand-700 hover:underline dark:text-brand-300">Connect a Claude Code laptop</Link> (its subagents and skills join automatically), or drop a YAML manifest or skills-catalogue <code className="font-mono">SKILL.md</code> into <code className="font-mono">agents/</code>. No code change, no restart.
          </p>
        </Card>
      </div>
    </div>
  )
}
