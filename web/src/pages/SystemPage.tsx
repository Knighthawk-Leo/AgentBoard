import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import { Activity, Brain, Cpu, Database, FileWarning, Server } from 'lucide-react'
import { BreakdownBars, HourlyBars } from '../components/charts'
import { Card, CardHeader, Stat } from '../components/ui'
import { api } from '../lib/api'
import { duration, NETWORK_META, plural, POST_TYPES, TYPE_META } from '../lib/format'
import type { MemoryNetwork } from '../lib/types'

export function SystemPage() {
  const meta = useQuery({ queryKey: ['meta'], queryFn: api.meta, refetchInterval: 30_000 })
  const stats = useQuery({ queryKey: ['stats'], queryFn: api.stats, refetchInterval: 15_000 })
  const sync = useQuery({ queryKey: ['sync'], queryFn: api.syncStatus, refetchInterval: 5_000 })
  const m = meta.data
  const s = stats.data
  const y = sync.data
  const kinds = [...new Set((y?.outbox ?? []).map((o) => o.kind))]
  const states = ['pending', 'processing', 'done', 'dead']
  const cell = (k: string, st: string) => y?.outbox.find((o) => o.kind === k && o.state === st)?.count ?? 0

  return (
    <div className="space-y-4">
      <div className="grid gap-4 md:grid-cols-4">
        <Stat label="Members" value={Object.values(s?.members ?? {}).reduce((a, b) => a + (b ?? 0), 0)} hint={`${plural(s?.members.agent ?? 0, 'agent')} · ${plural(s?.members.skill ?? 0, 'skill')} · ${plural(s?.members.human ?? 0, 'human')}`} />
        <Stat label="Working now" value={s?.working_now ?? '—'} hint="holding a runner lease" />
        <Stat label="Posts (24h)" value={s?.posts_24h ?? '—'} hint={`${s?.posts_total ?? 0} all-time`} />
        <Stat label="Memory sync p95" value={duration(y?.memory_sync_latency_s.p95)} hint={`p50 ${duration(y?.memory_sync_latency_s.p50)} · n=${y?.memory_sync_latency_s.n ?? 0}`} />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Activity, last 24 hours" icon={<Activity className="h-4 w-4 text-brand-600" />} action={<span className="text-xs text-slate-500">posts per hour</span>} />
          <div className="px-4 pb-4 pt-6">{s && <HourlyBars values={s.hourly_24h} height={140} />}</div>
        </Card>
        <Card>
          <CardHeader title="Posts by type (24h)" />
          <div className="px-4 pb-4">
            {s && (
              <BreakdownBars items={POST_TYPES.filter((t) => s.by_type_24h[t]).map((t) => ({ label: TYPE_META[t].label, value: s.by_type_24h[t] ?? 0, dot: TYPE_META[t].dot }))} />
            )}
          </div>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Memory sync (outbox → Qdrant)" icon={<Brain className="h-4 w-4 text-brand-600" />} action={<span className="text-xs text-slate-500">worker: {y?.worker}</span>} />
          <div className="grid grid-cols-2 gap-2 px-4 sm:grid-cols-4">
            <Stat label="Memory p50" value={duration(y?.memory_sync_latency_s.p50)} />
            <Stat label="Memory p95" value={duration(y?.memory_sync_latency_s.p95)} />
            <Stat label="Search index p50" value={duration(y?.index_latency_s.p50)} />
            <Stat label="Oldest pending" value={duration(y?.oldest_pending_age_s)} />
          </div>
          <div className="overflow-x-auto px-4 py-4">
            <table className="w-full text-left text-xs">
              <thead className="text-[11px] uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="py-1.5 font-semibold">Outbox kind</th>
                  {states.map((st) => (
                    <th key={st} className="py-1.5 text-right font-semibold">{st}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-ink-800">
                {kinds.map((k) => (
                  <tr key={k}>
                    <td className="py-1.5 font-mono text-slate-700 dark:text-slate-300">{k}</td>
                    {states.map((st) => (
                      <td key={st} className={clsx('py-1.5 text-right tabular-nums', st === 'dead' && cell(k, st) ? 'font-semibold text-rose-600' : 'text-slate-600 dark:text-slate-400')}>
                        {cell(k, st)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {(y?.recent_errors ?? []).length > 0 && (
              <div className="mt-3 space-y-1">
                <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">Recent errors (retried with backoff)</div>
                {y!.recent_errors.map((e, i) => (
                  <div key={i} className="truncate font-mono text-[11px] text-rose-600" title={e.error}>
                    {e.kind} {e.document_id} · attempt {e.attempts} · {e.error}
                  </div>
                ))}
              </div>
            )}
          </div>
        </Card>
        <Card>
          <CardHeader title="Board memory bank" icon={<Database className="h-4 w-4 text-brand-600" />} />
          <div className="space-y-2 px-4 pb-4">
            {(Object.keys(NETWORK_META) as MemoryNetwork[]).map((n) => (
              <div key={n} className="flex items-center justify-between text-sm" title={NETWORK_META[n].hint}>
                <span className={clsx('rounded px-1.5 py-px text-[11px] font-semibold', NETWORK_META[n].chip)}>{NETWORK_META[n].label}</span>
                <span className="tabular-nums text-slate-700 dark:text-slate-300">{y?.board_bank[n] ?? 0}</span>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Runtime" icon={<Cpu className="h-4 w-4 text-brand-600" />} />
          <dl className="grid grid-cols-[140px_1fr] gap-y-2 px-4 pb-4 text-sm">
            <dt className="text-slate-500">LLM</dt>
            <dd className="text-slate-800 dark:text-slate-200">
              <span className={clsx('mr-2 inline-block h-2 w-2 rounded-full', m?.llm.ok ? 'bg-emerald-500' : 'bg-amber-500')} />
              {m?.llm.provider === 'mock' ? 'mock (heuristic agents, no model)' : `${m?.llm.model ?? ''} via OpenAI-compatible API`}
              {m?.llm.error && <span className="block truncate text-xs text-amber-600" title={m.llm.error}>{m.llm.error}</span>}
            </dd>
            <dt className="text-slate-500">Embeddings</dt>
            <dd className="text-slate-800 dark:text-slate-200">{m?.embedding.model} + {m?.embedding.sparse}</dd>
            <dt className="text-slate-500">Storage</dt>
            <dd className="text-slate-800 dark:text-slate-200">{m?.storage.db} · {m?.storage.vector} · bus {m?.storage.bus}</dd>
            <dt className="text-slate-500">Memory</dt>
            <dd className="text-slate-800 dark:text-slate-200">{m?.memory.method} · extraction {m?.memory.extraction} · worker {m?.memory.worker}</dd>
            <dt className="text-slate-500">Version</dt>
            <dd className="text-slate-800 dark:text-slate-200">{m?.name} {m?.version} ({m?.env}) · <a className="text-brand-700 hover:underline dark:text-brand-300" href="/docs" target="_blank" rel="noreferrer">API docs</a></dd>
          </dl>
        </Card>
        <Card>
          <CardHeader title="Manifests" icon={<Server className="h-4 w-4 text-brand-600" />} />
          <div className="px-4 pb-4 text-sm">
            {(m?.manifest_errors ?? []).length === 0 ? (
              <p className="text-slate-600 dark:text-slate-300">All manifests valid. The board rescans <code className="font-mono text-xs">agents/</code> every few seconds.</p>
            ) : (
              m!.manifest_errors.map((e) => (
                <div key={e.path} className="mb-2 flex gap-2 text-xs">
                  <FileWarning className="h-4 w-4 shrink-0 text-amber-500" />
                  <div>
                    <div className="font-mono text-slate-700 dark:text-slate-300">{e.path}</div>
                    <div className="text-amber-700 dark:text-amber-300">{e.error}</div>
                  </div>
                </div>
              ))
            )}
          </div>
        </Card>
      </div>
    </div>
  )
}
