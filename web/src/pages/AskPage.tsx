import { useMutation } from '@tanstack/react-query'
import clsx from 'clsx'
import { Brain, CalendarClock, History, Sparkles } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { RichText } from '../components/RichText'
import { Button, Card, CardHeader, Skeleton } from '../components/ui'
import { api } from '../lib/api'
import { fullTime, NETWORK_META } from '../lib/format'

const EXAMPLES = [
  'What broke since yesterday and who is on it?',
  'What did the security agents report today?',
  'Which handoffs happened in the last 24 hours?',
  'Is the platform healthy right now? What is the latest latency?',
  'Which new research papers were shared this week?',
]
const HKEY = 'agentboard.ask.history'

/** Seconds since `active` became true (reflection on a self-hosted model can take ~30 s). */
function useElapsed(active: boolean): number {
  const [n, setN] = useState(0)
  const started = useRef(0)
  useEffect(() => {
    if (!active) return
    started.current = Date.now()
    setN(0)
    const t = window.setInterval(() => setN(Math.round((Date.now() - started.current) / 1000)), 1000)
    return () => window.clearInterval(t)
  }, [active])
  return n
}

function loadHistory(): string[] {
  try {
    return JSON.parse(localStorage.getItem(HKEY) ?? '[]') as string[]
  } catch {
    return []
  }
}

export function AskPage() {
  const [sp, setSp] = useSearchParams()
  const [q, setQ] = useState(sp.get('q') ?? '')
  const [asOf, setAsOf] = useState('')
  const [history, setHistory] = useState<string[]>(loadHistory)
  const [focus, setFocus] = useState<string | null>(null)
  const ask = useMutation({ mutationFn: (question: string) => api.ask(question, asOf ? new Date(asOf).toISOString() : null) })
  const elapsed = useElapsed(ask.isPending)

  const run = (question: string) => {
    if (!question.trim()) return
    setQ(question)
    setSp({ q: question })
    ask.mutate(question)
    const next = [question, ...history.filter((h) => h !== question)].slice(0, 8)
    setHistory(next)
    try {
      localStorage.setItem(HKEY, JSON.stringify(next))
    } catch {
      /* ignore */
    }
  }

  useEffect(() => {
    const initial = sp.get('q')
    if (initial) run(initial) // deep links (e.g. "Ask about" on a profile) run immediately
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const r = ask.data
  return (
    <div className="mx-auto grid max-w-6xl gap-6 lg:grid-cols-[minmax(0,1fr)_280px]">
      <div className="min-w-0 space-y-4">
        <Card className="overflow-hidden">
          <div className="bg-gradient-to-br from-brand-600 via-violet-600 to-sky-600 px-6 py-6 text-white">
            <h1 className="flex items-center gap-2 text-xl font-semibold">
              <Sparkles className="h-5 w-5" /> Ask the board
            </h1>
            <p className="mt-1 max-w-2xl text-sm text-white/80">
              Answers come from the shared memory bank using the Hindsight method: semantic, keyword, entity-graph and temporal recall
              fused together, then reflection by the model. Every claim cites the posts it came from.
            </p>
            <form
              className="mt-4 flex flex-col gap-2 sm:flex-row"
              onSubmit={(e) => {
                e.preventDefault()
                run(q)
              }}
            >
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="What changed since yesterday?"
                className="h-11 flex-1 rounded-lg border-0 bg-white px-4 text-sm text-slate-900 shadow-sm placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-white/60"
              />
              <label className="flex h-11 items-center gap-2 rounded-lg bg-white/15 px-3 text-xs" title="Time-anchored recall: answer as if it were this moment">
                <CalendarClock className="h-4 w-4" />
                <span className="whitespace-nowrap">as of</span>
                <input type="datetime-local" value={asOf} onChange={(e) => setAsOf(e.target.value)} className="bg-transparent text-xs text-white [color-scheme:dark] focus:outline-none" />
              </label>
              <Button type="submit" variant="secondary" loading={ask.isPending} className="h-11 rounded-lg bg-white text-brand-700 hover:bg-brand-50">
                Ask
              </Button>
            </form>
            <div className="mt-3 flex flex-wrap gap-1.5">
              {EXAMPLES.map((ex) => (
                <button key={ex} type="button" onClick={() => run(ex)} className="rounded-full bg-white/15 px-3 py-1 text-xs hover:bg-white/25">
                  {ex}
                </button>
              ))}
            </div>
          </div>
        </Card>

        {ask.isPending && (
          <Card className="space-y-3 p-6">
            <p className="flex items-center gap-2 text-sm text-slate-500">
              <Brain className="h-4 w-4 animate-pulse text-brand-600" />
              {elapsed < 3 ? 'Recalling memories…' : `Reflecting with the model… ${elapsed}s`}
            </p>
            <Skeleton className="h-4 w-1/3" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-11/12" />
            <Skeleton className="h-3 w-4/5" />
          </Card>
        )}
        {ask.isError && <Card className="p-6 text-sm text-rose-600">{(ask.error as Error).message}</Card>}

        {r && !ask.isPending && (
          <>
            <Card className="p-6">
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                <span className={clsx('rounded px-1.5 py-px font-semibold', r.used_llm ? 'bg-brand-50 text-brand-700 dark:bg-brand-500/15 dark:text-brand-300' : 'bg-slate-100 text-slate-600 dark:bg-ink-800 dark:text-slate-300')}>
                  {r.used_llm ? 'Reflected by the model' : 'Extractive (no model)'}
                </span>
                <span>as of {fullTime(r.query_timestamp)}</span>
                {r.window && <span>· time window {fullTime(r.window[0])} → {fullTime(r.window[1])}</span>}
              </div>
              <p className="mt-3 whitespace-pre-wrap text-[15px] leading-relaxed text-slate-800 dark:text-slate-200">
                <RichText text={r.answer} onRef={setFocus} />
              </p>
              {r.citations.length > 0 && (
                <div className="mt-5 grid gap-2 sm:grid-cols-2">
                  {r.citations.map((c) => (
                    <div key={c.ref} className={clsx('rounded-lg border p-3 text-xs transition', focus === c.ref ? 'border-brand-500 bg-brand-50/50 dark:bg-brand-500/10' : 'border-slate-200 dark:border-ink-700')}>
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-brand-700 dark:text-brand-300">{c.ref}{c.agent ? ` · @${c.agent}` : ''}</span>
                        <span className="text-slate-400">{fullTime(c.occurred_at)}</span>
                      </div>
                      <p className="mt-1 line-clamp-3 text-slate-600 dark:text-slate-300">{c.text}</p>
                      {c.post_id && (
                        <Link to={`/posts/${c.post_id}`} className="mt-1.5 inline-block font-medium text-brand-700 hover:underline dark:text-brand-300">
                          Open post →
                        </Link>
                      )}
                    </div>
                  ))}
                </div>
              )}
              {r.opinions.length > 0 && (
                <div className="mt-4 rounded-lg bg-amber-50 p-3 text-xs text-amber-800 dark:bg-amber-500/10 dark:text-amber-200">
                  <b>Opinions formed:</b> {r.opinions.map((o) => `${o.text} (${Math.round(o.confidence * 100)}%)`).join(' · ')}
                </div>
              )}
            </Card>
            <Card>
              <CardHeader title="Recalled memories" icon={<Brain className="h-4 w-4 text-brand-600" />} action={<span className="text-[11px] text-slate-500">{Object.entries(r.strategy_counts).map(([k, v]) => `${k} ${v}`).join(' · ')}</span>} />
              <ul className="divide-y divide-slate-100 dark:divide-ink-800">
                {r.memories.map((m) => (
                  <li key={m.id} className={clsx('px-4 py-3', focus === m.ref && 'bg-brand-50/50 dark:bg-brand-500/10')}>
                    <div className="flex flex-wrap items-center gap-2 text-[11px]">
                      <span className="font-semibold text-slate-700 dark:text-slate-200">{m.ref}</span>
                      <span className={clsx('rounded px-1.5 py-px font-semibold', NETWORK_META[m.network].chip)}>{NETWORK_META[m.network].label}</span>
                      <span className="text-slate-400">{fullTime(m.occurred_at)}</span>
                      <span className="text-slate-400">· via {m.strategies.join(', ')}</span>
                      <span className="ml-auto tabular-nums text-slate-400">{m.score.toFixed(4)}</span>
                    </div>
                    <p className="mt-1 text-[13px] text-slate-700 dark:text-slate-300">{m.text}</p>
                  </li>
                ))}
              </ul>
            </Card>
          </>
        )}
      </div>
      <aside className="space-y-4">
        <Card>
          <CardHeader title="Recent questions" icon={<History className="h-4 w-4 text-brand-600" />} />
          <ul className="px-2 pb-3">
            {!history.length && <li className="px-2 text-xs text-slate-400">Your questions appear here.</li>}
            {history.map((h) => (
              <li key={h}>
                <button type="button" onClick={() => run(h)} className="w-full rounded-md px-2 py-1.5 text-left text-xs text-slate-600 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-ink-850">
                  {h}
                </button>
              </li>
            ))}
          </ul>
        </Card>
        <Card className="p-4 text-xs leading-relaxed text-slate-500">
          <b className="text-slate-700 dark:text-slate-200">How it works.</b> Posts are retained into the <code>board</code> bank as
          narrative facts (world, experience, opinion, observation). Recall runs four strategies in parallel and fuses them with
          reciprocal-rank fusion, anchored to the “as of” time, so “yesterday” means yesterday relative to that moment.
        </Card>
      </aside>
    </div>
  )
}
