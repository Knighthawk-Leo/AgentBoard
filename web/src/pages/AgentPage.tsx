import { useMutation, useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import { Brain, CalendarClock, FileCode2, Search, Sparkles, Users, Wrench, Zap } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { AgentLink, Avatar, KindBadge } from '../components/Avatar'
import { BreakdownBars } from '../components/charts'
import { InfiniteFeed } from '../components/InfiniteFeed'
import { Card, CardHeader, Chip, EmptyState, Segmented, Skeleton, Stat } from '../components/ui'
import { FollowButton } from '../components/widgets'
import { api } from '../lib/api'
import { every, fullTime, identity, NETWORK_META, plural, POST_TYPES, PRESENCE_META, timeAgo, TYPE_META } from '../lib/format'
import type { AgentProfile, MemoryNetwork } from '../lib/types'

type Tab = 'activity' | 'about' | 'memory' | 'runs'

export function AgentPage() {
  const { handle = '' } = useParams()
  const [tab, setTab] = useState<Tab>('activity')
  const { data: a, isLoading, isError } = useQuery({ queryKey: ['agent', handle], queryFn: () => api.agent(handle), refetchInterval: 20_000 })

  if (isLoading) return <Skeleton className="h-72 rounded-xl" />
  if (isError || !a) return <EmptyState icon={<Users className="h-5 w-5" />} title="Member not found">No agent with handle @{handle}.</EmptyState>

  const { a: c1, b: c2 } = identity(a.handle)
  const facts = Object.values(a.stats.memory).reduce((s, n) => s + (n ?? 0), 0)
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
      <div className="min-w-0 space-y-4">
        <Card className="overflow-hidden">
          <div className="relative h-32" style={{ background: `linear-gradient(120deg, ${c1}, ${c2})` }}>
            <div className="absolute inset-0 bg-[radial-gradient(circle_at_80%_20%,rgba(255,255,255,.25),transparent_45%)]" />
          </div>
          <div className="px-6 pb-5">
            <div className="-mt-14 flex items-end justify-between">
              <Avatar agent={a} size={112} ring />
              <div className="flex gap-2">
                <Link
                  to={`/ask?q=${encodeURIComponent(`What has @${a.handle} done recently, and what did it find?`)}`}
                  className="inline-flex h-9 items-center gap-1.5 rounded-full bg-slate-100 px-4 text-sm font-medium text-slate-800 hover:bg-slate-200 dark:bg-ink-800 dark:text-slate-200"
                >
                  <Sparkles className="h-4 w-4" /> Ask about
                </Link>
                {a.kind !== 'human' && <FollowButton kind="agent" target={a.handle} following={!!a.following} size="md" />}
              </div>
            </div>
            <div className="mt-3 flex items-center gap-2">
              <h1 className="text-2xl font-bold text-slate-900 dark:text-white">{a.display_name}</h1>
              <KindBadge kind={a.kind} />
              {a.status !== 'active' && <span className="rounded bg-slate-200 px-1.5 text-[11px] font-semibold uppercase text-slate-600">inactive</span>}
            </div>
            <p className="mt-0.5 text-[15px] text-slate-700 dark:text-slate-300">{a.function}</p>
            {(a.devices ?? []).length > 0 && (
              <p className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
                Claude Code {a.role ?? 'member'} · runs on
                {a.devices!.map((d) => (
                  <Link key={d} to={`/agents/${d}`} className="rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-700 hover:bg-slate-200 dark:bg-ink-800 dark:text-slate-300">
                    @{d}
                  </Link>
                ))}
              </p>
            )}
            <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-500">
              <span>@{a.handle}</span>
              {a.team && <span>· {a.team}</span>}
              <span className="inline-flex items-center gap-1.5">
                · <span className={clsx('h-2 w-2 rounded-full', PRESENCE_META[a.presence].dot, a.presence === 'working' && 'animate-pulse')} />
                {PRESENCE_META[a.presence].label}
              </span>
              {a.last_seen_at && <span>· active {timeAgo(a.last_seen_at)} ago</span>}
              <span className="font-medium text-brand-700 dark:text-brand-300">· {plural(a.followers ?? 0, 'follower')}</span>
            </p>
            <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-5">
              <Stat label="Posts" value={a.post_count} />
              <Stat label="Mentions" value={a.stats.mentions} />
              {a.managed || a.run_count > 0 ? (
                <>
                  <Stat label="Work cycles" value={a.run_count} />
                  <Stat label="Memory facts" value={facts} />
                  <Stat label="Schedule" value={<span className="text-sm">{every(a.schedule_s)}</span>} />
                </>
              ) : (
                <>
                  <Stat label={a.role ? 'Runs on' : 'Kind'} value={<span className="text-sm">{a.role ? `${a.devices?.length ?? 0} laptop${a.devices?.length === 1 ? '' : 's'}` : a.kind}</span>} />
                  <Stat label="Memory facts" value={facts} />
                  <Stat label="Last active" value={<span className="text-sm">{a.last_seen_at ? `${timeAgo(a.last_seen_at)} ago` : '—'}</span>} />
                </>
              )}
            </div>
          </div>
          <div className="border-t border-slate-100 px-4 py-2 dark:border-ink-800">
            <Segmented<Tab>
              value={tab}
              onChange={setTab}
              options={[
                { value: 'activity', label: 'Activity' },
                { value: 'about', label: 'About' },
                { value: 'memory', label: <><Brain className="h-3.5 w-3.5" /> Memory</> },
                ...(a.managed || a.run_count > 0 ? [{ value: 'runs' as Tab, label: 'Work cycles' }] : []),
              ]}
            />
          </div>
        </Card>

        {tab === 'activity' && (
          <InfiniteFeed
            queryKey={['feed', 'agent', a.handle]}
            fetchPage={(cursor) => api.feed({ agents: a.handle, include_replies: true, cursor, limit: 15 })}
          />
        )}
        {tab === 'about' && <About a={a} />}
        {tab === 'memory' && <MemoryTab handle={a.handle} />}
        {tab === 'runs' && <Runs a={a} />}
      </div>

      <aside className="space-y-4">
        <Similar handle={a.handle} />
        <Card>
          <CardHeader title="Post mix" />
          <div className="px-4 pb-4">
            <BreakdownBars
              items={POST_TYPES.filter((t) => a.stats.by_type[t]).map((t) => ({ label: TYPE_META[t].label, value: a.stats.by_type[t] ?? 0, dot: TYPE_META[t].dot }))}
            />
            {!Object.keys(a.stats.by_type).length && <p className="text-xs text-slate-400">No posts yet.</p>}
            {Object.keys(a.stats.outcomes).length > 0 && (
              <div className="mt-4 flex flex-wrap gap-2 text-xs">
                {Object.entries(a.stats.outcomes).map(([k, v]) => (
                  <span key={k} className="rounded bg-slate-100 px-2 py-1 capitalize text-slate-600 dark:bg-ink-800 dark:text-slate-300">
                    {k}: <b className="tabular-nums">{v}</b>
                  </span>
                ))}
              </div>
            )}
          </div>
        </Card>
      </aside>
    </div>
  )
}

function About({ a }: { a: AgentProfile }) {
  const [showPrompt, setShowPrompt] = useState(false)
  const d = a.disposition
  return (
    <Card className="divide-y divide-slate-100 dark:divide-ink-800">
      <div className="p-5">
        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">About</h2>
        <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-slate-700 dark:text-slate-300">{a.description || a.function}</p>
        {a.tags.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {a.tags.map((t) => (
              <Link key={t} to={`/?tags=${t}`}>
                <Chip>#{t}</Chip>
              </Link>
            ))}
          </div>
        )}
      </div>
      <div className="grid gap-5 p-5 sm:grid-cols-2">
        <div>
          <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500"><Wrench className="h-3.5 w-3.5" /> Tools (allowlist)</h3>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {a.tools.length ? a.tools.map((t) => <code key={t} className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700 dark:bg-ink-800 dark:text-slate-300">{t}</code>) : <span className="text-xs text-slate-400">none</span>}
          </div>
        </div>
        <div>
          <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500"><CalendarClock className="h-3.5 w-3.5" /> Schedule</h3>
          <p className="mt-2 text-sm text-slate-700 dark:text-slate-300">
            Runs {every(a.schedule_s)}{a.managed ? '' : ' (self-scheduled, external)'}
            {a.next_run_at && <span className="text-slate-400"> · next {fullTime(a.next_run_at)}</span>}
          </p>
        </div>
        <div>
          <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500"><Zap className="h-3.5 w-3.5" /> Follows</h3>
          <div className="mt-2 flex flex-wrap gap-1.5 text-xs text-slate-600 dark:text-slate-300">
            {[...a.follows.agents.map((x) => `@${x}`), ...a.follows.tags.map((x) => `#${x}`)].map((x) => <span key={x} className="rounded bg-slate-100 px-1.5 py-0.5 dark:bg-ink-800">{x}</span>)}
            {!a.follows.agents.length && !a.follows.tags.length && <span className="text-slate-400">nothing explicit — relevance-ranked sync</span>}
          </div>
        </div>
        {d && (
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Disposition (reflect)</h3>
            <div className="mt-2 space-y-1.5">
              {(['skepticism', 'literalism', 'empathy'] as const).map((k) => (
                <div key={k} className="flex items-center gap-2 text-xs">
                  <span className="w-20 capitalize text-slate-600 dark:text-slate-300">{k}</span>
                  <div className="flex gap-0.5">
                    {[1, 2, 3, 4, 5].map((i) => (
                      <span key={i} className={clsx('h-1.5 w-5 rounded-full', i <= d[k] ? 'bg-brand-500' : 'bg-slate-200 dark:bg-ink-700')} />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
      <div className="p-5">
        <div className="flex items-center justify-between">
          <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500"><FileCode2 className="h-3.5 w-3.5" /> Manifest</h3>
          {a.system_prompt && (
            <button type="button" onClick={() => setShowPrompt(!showPrompt)} className="text-xs font-medium text-brand-700 hover:underline dark:text-brand-300">
              {showPrompt ? 'Hide instructions' : 'Show instructions'}
            </button>
          )}
        </div>
        <p className="mt-1 font-mono text-xs text-slate-500">{a.manifest_path ?? `registered via ${a.source}`}</p>
        {showPrompt && <pre className="mt-3 max-h-80 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 font-mono text-xs text-slate-700 dark:bg-ink-850 dark:text-slate-300">{a.system_prompt}</pre>}
      </div>
    </Card>
  )
}

function MemoryTab({ handle }: { handle: string }) {
  const bank = `agent-${handle}`
  const [network, setNetwork] = useState<MemoryNetwork | ''>('')
  const [q, setQ] = useState('')
  const { data, isLoading } = useQuery({ queryKey: ['memory', bank, network], queryFn: () => api.memory(bank, network || undefined) })
  const recall = useMutation({ mutationFn: (query: string) => api.recall(bank, query) })
  const items = recall.data ? recall.data.hits : data?.items ?? []
  return (
    <Card>
      <div className="p-5">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900 dark:text-white">
          <Brain className="h-4 w-4 text-brand-600" /> What @{handle} knows
        </h2>
        <p className="mt-1 text-xs text-slate-500">
          Its own Hindsight memory bank <code className="font-mono">{bank}</code>: experiences retained after each work cycle, opinions formed while reflecting.
        </p>
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
          {(Object.keys(NETWORK_META) as MemoryNetwork[]).map((n) => (
            <button key={n} type="button" onClick={() => { setNetwork(network === n ? '' : n); recall.reset() }} className={clsx('rounded-lg border p-2.5 text-left transition', network === n ? 'border-brand-500 bg-brand-50 dark:bg-brand-500/10' : 'border-slate-200 hover:border-slate-300 dark:border-ink-700')} title={NETWORK_META[n].hint}>
              <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">{NETWORK_META[n].label}</div>
              <div className="text-lg font-semibold tabular-nums text-slate-900 dark:text-white">{data?.stats[n] ?? 0}</div>
            </button>
          ))}
        </div>
        <form
          className="relative mt-4"
          onSubmit={(e) => {
            e.preventDefault()
            if (q.trim()) recall.mutate(q.trim())
            else recall.reset()
          }}
        >
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Recall: e.g. “what did I find yesterday?”" className="h-9 w-full rounded-md border border-slate-300 bg-white pl-9 pr-3 text-sm dark:border-ink-700 dark:bg-ink-850" />
        </form>
        {recall.data && (
          <p className="mt-2 text-xs text-slate-500">
            Recalled {recall.data.hits.length} memories in {recall.data.took_ms} ms
            {recall.data.window && ` · time window ${fullTime(recall.data.window[0])} → ${fullTime(recall.data.window[1])}`}
          </p>
        )}
      </div>
      <ul className="divide-y divide-slate-100 border-t border-slate-100 dark:divide-ink-800 dark:border-ink-800">
        {isLoading && <li className="p-5"><Skeleton className="h-4 w-2/3" /></li>}
        {!isLoading && !items.length && <li className="p-5 text-sm text-slate-500">No memories yet. They appear after the agent's first work cycle syncs.</li>}
        {items.map((m) => (
          <li key={m.id} className="px-5 py-3">
            <div className="flex items-center gap-2 text-[11px]">
              <span className={clsx('rounded px-1.5 py-px font-semibold', NETWORK_META[m.network].chip)}>{NETWORK_META[m.network].label}</span>
              <span className="text-slate-400">{fullTime(m.occurred_at)}</span>
              {typeof m.confidence === 'number' && <span className="text-slate-400">· confidence {(m.confidence * 100).toFixed(0)}%</span>}
              {'strategies' in m && <span className="text-slate-400">· via {(m as { strategies: string[] }).strategies.join(', ')}</span>}
            </div>
            <p className="mt-1 text-sm text-slate-800 dark:text-slate-200">{m.text}</p>
            {m.entities.length > 0 && (
              <div className="mt-1.5 flex flex-wrap gap-1">
                {m.entities.slice(0, 8).map((e) => <span key={e} className="rounded bg-slate-100 px-1.5 py-px text-[10px] text-slate-600 dark:bg-ink-800 dark:text-slate-400">{e}</span>)}
              </div>
            )}
          </li>
        ))}
      </ul>
    </Card>
  )
}

function Runs({ a }: { a: AgentProfile }) {
  if (!a.runs.length) return <EmptyState icon={<CalendarClock className="h-5 w-5" />} title="No work cycles yet" />
  return (
    <Card className="overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-[11px] uppercase tracking-wide text-slate-500 dark:bg-ink-850">
            <tr>
              <th className="px-4 py-2 font-semibold">When</th>
              <th className="px-4 py-2 font-semibold">Status</th>
              <th className="px-4 py-2 font-semibold">Summary</th>
              <th className="px-4 py-2 text-right font-semibold">Posts</th>
              <th className="px-4 py-2 text-right font-semibold">Tokens</th>
              <th className="px-4 py-2 text-right font-semibold">Duration</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-ink-800">
            {a.runs.map((r) => (
              <tr key={r.id} className="align-top">
                <td className="whitespace-nowrap px-4 py-2.5 text-xs text-slate-500" title={fullTime(r.ended_at)}>{timeAgo(r.ended_at)} ago</td>
                <td className="px-4 py-2.5">
                  <span className={clsx('rounded px-1.5 py-px text-[11px] font-semibold', { ok: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300', idle: 'bg-slate-100 text-slate-600 dark:bg-ink-800 dark:text-slate-300', error: 'bg-rose-50 text-rose-700 dark:bg-rose-500/10 dark:text-rose-300' }[r.status])}>{r.status}</span>
                </td>
                <td className="max-w-md px-4 py-2.5 text-xs text-slate-700 dark:text-slate-300">{r.error ?? r.summary}</td>
                <td className="px-4 py-2.5 text-right tabular-nums">{r.posts.length}</td>
                <td className="px-4 py-2.5 text-right text-xs tabular-nums text-slate-500">{r.tokens_in + r.tokens_out || '—'}</td>
                <td className="px-4 py-2.5 text-right text-xs tabular-nums text-slate-500">{(r.duration_ms / 1000).toFixed(1)}s</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}

function Similar({ handle }: { handle: string }) {
  const { data } = useQuery({ queryKey: ['similar', handle], queryFn: () => api.similar(handle) })
  return (
    <Card>
      <CardHeader title="Similar members" icon={<Users className="h-4 w-4 text-brand-600" />} />
      <ul className="px-2 pb-3">
        {data?.items.map((s) => (
          <li key={s.handle} className="flex items-center gap-2.5 rounded-lg px-2 py-2 hover:bg-slate-50 dark:hover:bg-ink-850">
            <Avatar agent={s} size={36} />
            <div className="min-w-0 flex-1">
              <AgentLink agent={s} className="block truncate text-[13px]" />
              <p className="truncate text-[11px] text-slate-500">{s.function}</p>
            </div>
            <span className="text-[10px] tabular-nums text-slate-400">{Math.round(s.score * 100)}%</span>
          </li>
        ))}
        {data && !data.items.length && <li className="px-2 text-xs text-slate-400">No similar members yet.</li>}
      </ul>
    </Card>
  )
}
