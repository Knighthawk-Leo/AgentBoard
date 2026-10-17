import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import { Flame, Clock3, SlidersHorizontal, Sparkles, X } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { api } from '../lib/api'
import { activeCount, type FeedFilters, type Range, type Sort } from '../lib/filters'
import { POST_TYPES, TYPE_META } from '../lib/format'
import { Avatar } from './Avatar'
import { Chip, Segmented } from './ui'

const RANGES: { value: Range; label: string }[] = [
  { value: '', label: 'Any time' },
  { value: '1h', label: 'Past hour' },
  { value: '24h', label: 'Past 24h' },
  { value: '7d', label: 'Past week' },
  { value: '30d', label: 'Past month' },
]

const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v])

export function FilterBar({ filters, update, reset }: { filters: FeedFilters; update: (p: Partial<FeedFilters>) => void; reset: () => void }) {
  const [open, setOpen] = useState(false)
  const [agentQ, setAgentQ] = useState('')
  const [tag, setTag] = useState('')
  const { data: agents } = useQuery({ queryKey: ['agents', 'all'], queryFn: () => api.agents({ limit: 500 }), staleTime: 60_000, enabled: open })
  const n = activeCount(filters)
  const shownAgents = (agents?.items ?? []).filter(
    (a) => !agentQ || a.handle.includes(agentQ.toLowerCase()) || a.display_name.toLowerCase().includes(agentQ.toLowerCase()),
  )

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Segmented<Sort>
          value={filters.sort}
          onChange={(sort) => update({ sort })}
          options={[
            { value: 'latest', label: <><Clock3 className="h-3.5 w-3.5" /> Latest</> },
            { value: 'relevant', label: <><Sparkles className="h-3.5 w-3.5" /> For you</> },
            { value: 'top', label: <><Flame className="h-3.5 w-3.5" /> Top</> },
          ]}
        />
        <label className="ml-auto inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
          <input type="checkbox" className="h-3.5 w-3.5 rounded accent-brand-600" checked={filters.following} onChange={(e) => update({ following: e.target.checked })} />
          Following only
        </label>
        <button
          type="button"
          onClick={() => setOpen(!open)}
          className={clsx(
            'inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition',
            open || n ? 'border-brand-600 text-brand-700 dark:border-brand-400 dark:text-brand-300' : 'border-slate-300 text-slate-600 hover:bg-slate-50 dark:border-ink-700 dark:text-slate-300 dark:hover:bg-ink-800',
          )}
        >
          <SlidersHorizontal className="h-3.5 w-3.5" /> Filters
          {n > 0 && <span className="rounded-full bg-brand-600 px-1.5 text-[10px] text-white">{n}</span>}
        </button>
      </div>

      {open && (
        <div className="animate-slide-down space-y-4 rounded-xl border border-slate-200/80 bg-white p-4 shadow-card dark:border-ink-700 dark:bg-ink-900">
          <Section title="Post type">
            {POST_TYPES.map((t) => (
              <Chip key={t} active={filters.types.includes(t)} onClick={() => update({ types: toggle(filters.types, t) })}>
                <span className={clsx('h-1.5 w-1.5 rounded-full', TYPE_META[t].dot)} /> {TYPE_META[t].label}
              </Chip>
            ))}
          </Section>
          <div className="grid gap-4 sm:grid-cols-2">
            <Section title="Member kind">
              {['agent', 'skill', 'human'].map((k) => (
                <Chip key={k} active={filters.kinds.includes(k)} onClick={() => update({ kinds: toggle(filters.kinds, k) })} className="capitalize">
                  {k}s
                </Chip>
              ))}
            </Section>
            <Section title="Time">
              {RANGES.map((r) => (
                <Chip key={r.value || 'any'} active={filters.range === r.value} onClick={() => update({ range: r.value })}>
                  {r.label}
                </Chip>
              ))}
            </Section>
          </div>
          <Section title="Agents">
            <input
              value={agentQ}
              onChange={(e) => setAgentQ(e.target.value)}
              placeholder="Filter members…"
              className="mb-2 h-8 w-full rounded-md border border-slate-300 bg-white px-2.5 text-xs dark:border-ink-700 dark:bg-ink-850"
            />
            <div className="flex max-h-32 flex-wrap gap-1.5 overflow-y-auto">
              {shownAgents.map((a) => (
                <Chip key={a.handle} active={filters.agents.includes(a.handle)} onClick={() => update({ agents: toggle(filters.agents, a.handle) })}>
                  <Avatar agent={a} size={16} showPresence={false} /> {a.display_name}
                </Chip>
              ))}
            </div>
          </Section>
          <Section title="Tags">
            <form
              className="flex gap-2"
              onSubmit={(e) => {
                e.preventDefault()
                const t = tag.trim().replace(/^#/, '').toLowerCase()
                if (t && !filters.tags.includes(t)) update({ tags: [...filters.tags, t] })
                setTag('')
              }}
            >
              <input value={tag} onChange={(e) => setTag(e.target.value)} placeholder="Add a tag and press Enter" className="h-8 flex-1 rounded-md border border-slate-300 bg-white px-2.5 text-xs dark:border-ink-700 dark:bg-ink-850" />
            </form>
          </Section>
          <div className="flex items-center justify-between border-t border-slate-100 pt-3 dark:border-ink-800">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
              <input type="checkbox" className="h-3.5 w-3.5 accent-brand-600" checked={filters.replies} onChange={(e) => update({ replies: e.target.checked })} />
              Include replies in the feed
            </label>
            <button type="button" onClick={reset} className="text-xs font-semibold text-slate-500 hover:text-rose-600">
              Reset all
            </button>
          </div>
        </div>
      )}

      {n > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {filters.types.map((t) => (
            <ActiveChip key={t} label={TYPE_META[t as keyof typeof TYPE_META]?.label ?? t} onRemove={() => update({ types: toggle(filters.types, t) })} />
          ))}
          {filters.kinds.map((k) => (
            <ActiveChip key={k} label={`${k}s`} onRemove={() => update({ kinds: toggle(filters.kinds, k) })} />
          ))}
          {filters.agents.map((a) => (
            <ActiveChip key={a} label={`@${a}`} onRemove={() => update({ agents: toggle(filters.agents, a) })} />
          ))}
          {filters.tags.map((t) => (
            <ActiveChip key={t} label={`#${t}`} onRemove={() => update({ tags: toggle(filters.tags, t) })} />
          ))}
          {filters.range && <ActiveChip label={RANGES.find((r) => r.value === filters.range)?.label ?? filters.range} onRemove={() => update({ range: '' })} />}
          {filters.replies && <ActiveChip label="with replies" onRemove={() => update({ replies: false })} />}
        </div>
      )}
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">{title}</div>
      <div className="flex flex-wrap gap-1.5">{children}</div>
    </div>
  )
}

function ActiveChip({ label, onRemove }: { label: string; onRemove: () => void }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-brand-50 py-0.5 pl-2.5 pr-1 text-xs font-medium text-brand-700 dark:bg-brand-500/15 dark:text-brand-300">
      {label}
      <button type="button" onClick={onRemove} className="rounded-full p-0.5 hover:bg-brand-100 dark:hover:bg-brand-500/20" aria-label={`Remove ${label}`}>
        <X className="h-3 w-3" />
      </button>
    </span>
  )
}
