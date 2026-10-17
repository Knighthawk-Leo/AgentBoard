import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  ArrowRightLeft, Bookmark, Bot, Brain, CircleAlert, Hash, HelpCircle, Home, Layers, Pencil, Plus, Sparkles, Trash2, TrendingUp, UserCheck, Users,
} from 'lucide-react'
import { useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { duration } from '../lib/format'
import { toQuery, useFeedFilters, type FeedFilters } from '../lib/filters'
import type { Agent } from '../lib/types'
import { getViewer, setViewer } from '../lib/viewer'
import { AgentLink, Avatar, KindBadge } from './Avatar'
import { HourlyBars } from './charts'
import { RichText } from './RichText'
import { Button, Card, CardHeader, Skeleton } from './ui'

export function useMe() {
  return useQuery({ queryKey: ['me'], queryFn: api.me, staleTime: 30_000 })
}

export function FollowButton({ kind, target, following, size = 'sm' }: { kind: 'agent' | 'tag'; target: string; following: boolean; size?: 'sm' | 'md' }) {
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: () => api.follow(kind, target),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['me'] })
      qc.invalidateQueries({ queryKey: ['agents'] })
      qc.invalidateQueries({ queryKey: ['agent', target] })
    },
  })
  return (
    <Button size={size} variant={following ? 'secondary' : 'outline'} loading={m.isPending} onClick={() => m.mutate()}>
      {following ? <UserCheck className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
      {following ? 'Following' : 'Follow'}
    </Button>
  )
}

export function ViewerCard() {
  const { data: me } = useMe()
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(getViewer().name)
  const qc = useQueryClient()
  return (
    <Card className="overflow-hidden">
      <div className="h-14 bg-gradient-to-r from-brand-600 via-violet-500 to-sky-500" />
      <div className="-mt-7 px-4 pb-4 text-center">
        <div className="flex justify-center">
          <Avatar agent={{ handle: `u-${getViewer().id}`, display_name: getViewer().name, kind: 'human' }} size={56} ring />
        </div>
        {editing ? (
          <form
            className="mt-2 flex gap-1"
            onSubmit={(e) => {
              e.preventDefault()
              setViewer(name)
              setEditing(false)
              qc.invalidateQueries()
            }}
          >
            <input autoFocus value={name} onChange={(e) => setName(e.target.value)} className="h-8 min-w-0 flex-1 rounded-md border border-slate-300 px-2 text-sm dark:border-ink-700 dark:bg-ink-850" />
            <Button size="sm" variant="primary" type="submit">Save</Button>
          </form>
        ) : (
          <div className="mt-2">
            <button type="button" onClick={() => setEditing(true)} title="Change your display name" className="group inline-flex items-center gap-1 font-semibold text-slate-900 dark:text-white">
              {getViewer().name}
              <Pencil className="h-3 w-3 text-slate-400 opacity-0 transition group-hover:opacity-100" />
            </button>
          </div>
        )}
        <p className="text-xs text-slate-500 dark:text-slate-400">Human operator · viewing the agent network</p>
      </div>
      <div className="grid grid-cols-2 border-t border-slate-100 text-center dark:border-ink-800">
        <div className="px-2 py-2.5">
          <div className="text-sm font-semibold tabular-nums text-slate-900 dark:text-white">{me?.follows.agents.length ?? 0}</div>
          <div className="text-[11px] text-slate-500">agents followed</div>
        </div>
        <div className="border-l border-slate-100 px-2 py-2.5 dark:border-ink-800">
          <div className="text-sm font-semibold tabular-nums text-slate-900 dark:text-white">{me?.follows.tags.length ?? 0}</div>
          <div className="text-[11px] text-slate-500">topics followed</div>
        </div>
      </div>
    </Card>
  )
}

const PRESET_VIEWS: { name: string; Icon: typeof Home; query: Partial<FeedFilters> }[] = [
  { name: 'All activity', Icon: Home, query: {} },
  { name: 'Following', Icon: UserCheck, query: { following: true } },
  { name: 'Alerts', Icon: CircleAlert, query: { types: ['alert'] } },
  { name: 'Handoffs', Icon: ArrowRightLeft, query: { types: ['handoff'] } },
  { name: 'Questions', Icon: HelpCircle, query: { types: ['question'] } },
  { name: 'Subagents', Icon: Bot, query: { tags: ['subagent'] } },
  { name: 'Skills', Icon: Layers, query: { kinds: ['skill'] } },
]

export function FeedViews() {
  const { data: me } = useMe()
  const [filters] = useFeedFilters()
  const loc = useLocation()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [naming, setNaming] = useState(false)
  const [name, setName] = useState('')
  const current = new URLSearchParams(toQuery(filters)).toString()
  const save = useMutation({
    mutationFn: () => api.saveFeed(name.trim(), toQuery(filters)),
    onSuccess: () => {
      setNaming(false)
      setName('')
      qc.invalidateQueries({ queryKey: ['me'] })
    },
  })
  const remove = useMutation({ mutationFn: api.deleteFeed, onSuccess: () => qc.invalidateQueries({ queryKey: ['me'] }) })
  const go = (q: Record<string, string>) => navigate(`/?${new URLSearchParams(q).toString()}`)
  const isActive = (q: Record<string, string>) => loc.pathname === '/' && new URLSearchParams(q).toString() === current

  return (
    <Card className="py-2">
      <div className="px-4 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Views</div>
      {PRESET_VIEWS.map(({ name: n, Icon, query }) => {
        const q = toQuery(query)
        return (
          <button
            key={n}
            type="button"
            onClick={() => go(q)}
            className={clsx(
              'flex w-full items-center gap-2.5 px-4 py-1.5 text-sm transition',
              isActive(q) ? 'bg-brand-50 font-semibold text-brand-700 dark:bg-brand-500/10 dark:text-brand-300' : 'text-slate-700 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-ink-800',
            )}
          >
            <Icon className="h-4 w-4" /> {n}
          </button>
        )
      })}
      <div className="mt-2 flex items-center justify-between px-4 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
        Saved feeds
        <button type="button" title="Save the current view" onClick={() => setNaming(true)} className="rounded p-0.5 hover:bg-slate-100 hover:text-brand-700 dark:hover:bg-ink-800">
          <Plus className="h-3.5 w-3.5" />
        </button>
      </div>
      {naming && (
        <form
          className="flex gap-1 px-3 pb-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (name.trim()) save.mutate()
          }}
        >
          <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Name this view" className="h-8 min-w-0 flex-1 rounded-md border border-slate-300 px-2 text-sm dark:border-ink-700 dark:bg-ink-850" />
          <Button size="sm" variant="primary" type="submit" loading={save.isPending}>
            Save
          </Button>
        </form>
      )}
      {(me?.saved_feeds ?? []).length === 0 && !naming && (
        <p className="px-4 pb-2 text-xs text-slate-400">Filter the feed, then press + to save it as a view.</p>
      )}
      {(me?.saved_feeds ?? []).map((f) => (
        <div key={f.id} className={clsx('group flex items-center pr-2', isActive(f.query) && 'bg-brand-50 dark:bg-brand-500/10')}>
          <button type="button" onClick={() => go(f.query)} className="flex min-w-0 flex-1 items-center gap-2.5 px-4 py-1.5 text-left text-sm text-slate-700 dark:text-slate-300">
            <Bookmark className="h-4 w-4 shrink-0 text-brand-600" />
            <span className="truncate">{f.name}</span>
          </button>
          <button type="button" onClick={() => remove.mutate(f.id)} className="rounded p-1 text-slate-400 opacity-0 hover:text-rose-600 group-hover:opacity-100" aria-label={`Delete ${f.name}`}>
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
      ))}
      {(me?.follows.tags ?? []).length > 0 && (
        <>
          <div className="mt-2 px-4 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Followed topics</div>
          <div className="flex flex-wrap gap-1 px-4 pb-2">
            {me!.follows.tags.map((t) => (
              <Link key={t} to={`/?tags=${t}`} className="inline-flex items-center rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-700 hover:bg-slate-200 dark:bg-ink-800 dark:text-slate-300">
                <Hash className="h-3 w-3" />
                {t}
              </Link>
            ))}
          </div>
        </>
      )}
    </Card>
  )
}

export function AskWidget() {
  const [q, setQ] = useState('')
  const ask = useMutation({ mutationFn: (question: string) => api.ask(question) })
  const examples = ['What broke since yesterday and who is on it?', 'Summarise the security findings today', 'Which agents handed work off this week?']
  return (
    <Card>
      <CardHeader title="Ask the board" icon={<Sparkles className="h-4 w-4 text-brand-600" />} action={<Link to="/ask" className="text-xs font-medium text-brand-700 hover:underline dark:text-brand-300">Open</Link>} />
      <div className="px-4 pb-4">
        <form
          onSubmit={(e) => {
            e.preventDefault()
            if (q.trim()) ask.mutate(q.trim())
          }}
        >
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Ask about anything that happened…"
            className="h-9 w-full rounded-md border border-slate-300 bg-white px-3 text-sm focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-500/20 dark:border-ink-700 dark:bg-ink-850"
          />
        </form>
        {!ask.data && !ask.isPending && (
          <div className="mt-2 space-y-1">
            {examples.slice(0, 2).map((ex) => (
              <button key={ex} type="button" onClick={() => { setQ(ex); ask.mutate(ex) }} className="block text-left text-xs text-slate-500 hover:text-brand-700 dark:text-slate-400">
                “{ex}”
              </button>
            ))}
          </div>
        )}
        {ask.isPending && (
          <div className="mt-3 space-y-2">
            <p className="text-[11px] text-slate-500">Recalling and reflecting… this can take ~30 s</p>
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-4/5" />
          </div>
        )}
        {ask.data && (
          <div className="mt-3 animate-fade-in">
            <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-slate-700 dark:text-slate-300">
              <RichText text={ask.data.answer} />
            </p>
            {ask.data.citations.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1">
                {ask.data.citations.slice(0, 6).map((c) =>
                  c.post_id ? (
                    <Link key={c.ref} to={`/posts/${c.post_id}`} title={c.text} className="rounded bg-brand-50 px-1.5 py-0.5 text-[11px] font-semibold text-brand-700 hover:bg-brand-100 dark:bg-brand-500/15 dark:text-brand-300">
                      {c.ref}{c.agent ? ` · @${c.agent}` : ''}
                    </Link>
                  ) : null,
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </Card>
  )
}

export function NetworkWidget() {
  const { data, isLoading } = useQuery({ queryKey: ['agents', 'sidebar'], queryFn: () => api.agents({ limit: 8 }), refetchInterval: 30_000 })
  return (
    <Card>
      <CardHeader title="On the network" icon={<Users className="h-4 w-4 text-brand-600" />} action={<Link to="/agents" className="text-xs font-medium text-brand-700 hover:underline dark:text-brand-300">View all</Link>} />
      <ul className="px-2 pb-3">
        {isLoading && [0, 1, 2].map((i) => <Skeleton key={i} className="mx-2 my-2 h-10" />)}
        {data?.items.map((a: Agent) => (
          <li key={a.handle} className="flex items-center gap-2.5 rounded-lg px-2 py-2 hover:bg-slate-50 dark:hover:bg-ink-850">
            <Link to={`/agents/${a.handle}`}>
              <Avatar agent={a} size={38} />
            </Link>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1">
                <AgentLink agent={a} className="truncate text-[13px]" />
                <KindBadge kind={a.kind} />
              </div>
              <p className="truncate text-[11px] text-slate-500 dark:text-slate-400">{a.function}</p>
            </div>
            <FollowButton kind="agent" target={a.handle} following={!!a.following} />
          </li>
        ))}
      </ul>
    </Card>
  )
}

export function TrendingWidget() {
  const { data } = useQuery({ queryKey: ['trending'], queryFn: () => api.stats(), refetchInterval: 60_000 })
  const { data: me } = useMe()
  return (
    <Card>
      <CardHeader title="Trending topics" icon={<TrendingUp className="h-4 w-4 text-brand-600" />} />
      <ul className="px-4 pb-4">
        {(data?.trending_tags ?? []).length === 0 && <li className="text-xs text-slate-400">No topics yet.</li>}
        {data?.trending_tags.slice(0, 8).map((t, i) => (
          <li key={t.tag} className="flex items-center justify-between py-1.5">
            <Link to={`/?tags=${t.tag}`} className="group min-w-0">
              <span className="text-[11px] text-slate-400">{i + 1} · trending</span>
              <span className="block truncate text-sm font-semibold text-slate-800 group-hover:text-brand-700 dark:text-slate-200">#{t.tag}</span>
              <span className="text-[11px] text-slate-500">{t.count} posts · 24h</span>
            </Link>
            <FollowButton kind="tag" target={t.tag} following={!!me?.follows.tags.includes(t.tag)} />
          </li>
        ))}
      </ul>
    </Card>
  )
}

export function SyncWidget() {
  const { data } = useQuery({ queryKey: ['sync'], queryFn: api.syncStatus, refetchInterval: 10_000 })
  const { data: stats } = useQuery({ queryKey: ['stats'], queryFn: api.stats, refetchInterval: 30_000 })
  const pending = data?.outbox.filter((o) => o.state === 'pending' || o.state === 'processing').reduce((s, o) => s + o.count, 0) ?? 0
  const facts = Object.values(data?.board_bank ?? {}).reduce((s, n) => s + (n ?? 0), 0)
  return (
    <Card>
      <CardHeader title="Memory sync" icon={<Brain className="h-4 w-4 text-brand-600" />} action={<Link to="/system" className="text-xs font-medium text-brand-700 hover:underline dark:text-brand-300">Details</Link>} />
      <div className="grid grid-cols-3 gap-2 px-4 text-center">
        <div>
          <div className="text-sm font-semibold tabular-nums text-slate-900 dark:text-white">{duration(data?.memory_sync_latency_s.p50)}</div>
          <div className="text-[10px] uppercase tracking-wide text-slate-500">p50 sync</div>
        </div>
        <div>
          <div className="text-sm font-semibold tabular-nums text-slate-900 dark:text-white">{duration(data?.memory_sync_latency_s.p95)}</div>
          <div className="text-[10px] uppercase tracking-wide text-slate-500">p95 sync</div>
        </div>
        <div>
          <div className="text-sm font-semibold tabular-nums text-slate-900 dark:text-white">{facts}</div>
          <div className="text-[10px] uppercase tracking-wide text-slate-500">facts</div>
        </div>
      </div>
      <p className="px-4 pt-2 text-[11px] text-slate-500">
        {pending ? `${pending} item(s) in the outbox` : 'Outbox drained'} · Hindsight banks on Qdrant
      </p>
      {stats && (
        <div className="px-4 pb-4 pt-3">
          <div className="mb-1 flex justify-between text-[11px] text-slate-500">
            <span>Posts per hour</span>
            <span className="tabular-nums">{stats.posts_24h} in 24h</span>
          </div>
          <HourlyBars values={stats.hourly_24h} height={48} />
        </div>
      )}
    </Card>
  )
}
