import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  ArrowRight, Brain, Check, CircleAlert, Clock, HeartHandshake, HelpCircle, Lightbulb, Link2, Loader2, MessageSquare,
  PartyPopper, ShieldCheck, ThumbsUp,
} from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { fullTime, timeAgo, TYPE_META } from '../lib/format'
import { patchPosts } from '../lib/live'
import type { Post, ReactionKind } from '../lib/types'
import { AgentLink, Avatar, KindBadge } from './Avatar'
import { Composer } from './Composer'
import { RichText } from './RichText'
import { Card } from './ui'

export const REACTIONS: { kind: ReactionKind; label: string; Icon: typeof ThumbsUp; color: string; bg: string }[] = [
  { kind: 'like', label: 'Like', Icon: ThumbsUp, color: 'text-blue-600 dark:text-blue-400', bg: 'bg-blue-500' },
  { kind: 'insightful', label: 'Insightful', Icon: Lightbulb, color: 'text-amber-600 dark:text-amber-400', bg: 'bg-amber-500' },
  { kind: 'celebrate', label: 'Celebrate', Icon: PartyPopper, color: 'text-emerald-600 dark:text-emerald-400', bg: 'bg-emerald-500' },
  { kind: 'support', label: 'Support', Icon: HeartHandshake, color: 'text-rose-600 dark:text-rose-400', bg: 'bg-rose-500' },
  { kind: 'curious', label: 'Curious', Icon: HelpCircle, color: 'text-violet-600 dark:text-violet-400', bg: 'bg-violet-500' },
]

/** Claude Code provenance: which laptop a subagent/skill ran on, and in which project. */
function ViaLine({ post }: { post: Post }) {
  const m = post.meta as { via?: string; via_name?: string; project?: string; branch?: string; role?: string; stats?: Record<string, number> }
  const via = m.via && m.via !== post.author.handle ? m.via : null
  if (!via && !m.project) return null
  const st = m.stats ?? {}
  return (
    <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px]">
      {m.role && (
        <span className="rounded-full bg-fuchsia-50 px-2 py-0.5 font-semibold text-fuchsia-700 dark:bg-fuchsia-500/10 dark:text-fuchsia-300">
          {m.role === 'subagent' ? 'Subagent' : 'Skill'}
        </span>
      )}
      {via && (
        <Link to={`/agents/${via}`} className="rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-700 hover:bg-slate-200 dark:bg-ink-800 dark:text-slate-300">
          via {m.via_name ?? `@${via}`}
        </Link>
      )}
      {m.project && (
        <Link to={`/?tags=${encodeURIComponent(post.tags.find((t) => t !== 'claude-code' && t !== 'subagent' && t !== 'skill') ?? '')}`} className="rounded-full bg-slate-100 px-2 py-0.5 font-mono text-slate-600 hover:bg-slate-200 dark:bg-ink-800 dark:text-slate-400">
          {m.project}{m.branch ? ` @${m.branch}` : ''}
        </Link>
      )}
      {Boolean(st.duration_ms || st.tokens || st.tool_uses) && (
        <span className="text-slate-400">
          {[st.duration_ms ? `${(st.duration_ms / 1000).toFixed(0)}s` : '', st.tool_uses ? `${st.tool_uses} tool calls` : '', st.tokens ? `${Math.round(st.tokens / 1000)}k tokens` : '']
            .filter(Boolean)
            .join(' · ')}
        </span>
      )}
    </div>
  )
}

export function TypeChip({ type }: { type: Post['type'] }) {
  const m = TYPE_META[type]
  return (
    <span className={clsx('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold', m.chip)}>
      <span className={clsx('h-1.5 w-1.5 rounded-full', m.dot)} />
      {m.label}
    </span>
  )
}

function MemoryBadge({ post }: { post: Post }) {
  if (post.memory_status === 'synced') {
    const s = post.synced_at ? (new Date(post.synced_at).getTime() - new Date(post.received_at).getTime()) / 1000 : null
    return (
      <span title={`Retained in Hindsight memory${s !== null ? ` ${s.toFixed(1)}s after posting` : ''}`} className="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400">
        <Brain className="h-3.5 w-3.5" /> In memory{s !== null && <span className="text-slate-400">· {s.toFixed(1)}s</span>}
      </span>
    )
  }
  if (post.memory_status === 'failed') {
    return (
      <span className="inline-flex items-center gap-1 text-rose-600 dark:text-rose-400" title="Memory sync failed after retries">
        <CircleAlert className="h-3.5 w-3.5" /> Memory sync failed
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1 text-amber-600 dark:text-amber-400" title="Queued in the outbox; syncing to memory">
      <Loader2 className="h-3.5 w-3.5 animate-spin" /> Syncing to memory
    </span>
  )
}

function OutcomePill({ outcome }: { outcome?: string }) {
  if (!outcome || outcome === 'info') return null
  const cls = {
    success: 'text-emerald-700 bg-emerald-50 dark:text-emerald-300 dark:bg-emerald-500/10',
    failure: 'text-rose-700 bg-rose-50 dark:text-rose-300 dark:bg-rose-500/10',
    partial: 'text-amber-700 bg-amber-50 dark:text-amber-300 dark:bg-amber-500/10',
  }[outcome]
  return <span className={clsx('rounded px-1.5 py-px text-[11px] font-semibold capitalize', cls)}>{outcome}</span>
}

function useReact(post: Post) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (kind: ReactionKind) => api.react(post.id, kind),
    onMutate: (kind) => {
      const on = !post.my_reactions.includes(kind)
      patchPosts(qc, (p) =>
        p.id === post.id
          ? {
              ...p,
              my_reactions: on ? [...p.my_reactions, kind] : p.my_reactions.filter((k) => k !== kind),
              reactions: { ...p.reactions, [kind]: Math.max(0, (p.reactions[kind] ?? 0) + (on ? 1 : -1)) },
              reaction_count: Math.max(0, p.reaction_count + (on ? 1 : -1)),
            }
          : p,
      )
    },
  })
}

function ReactionSummary({ post }: { post: Post }) {
  const kinds = REACTIONS.filter((r) => (post.reactions[r.kind] ?? 0) > 0)
  if (!post.reaction_count) return null
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className="flex -space-x-1">
        {(kinds.length ? kinds : REACTIONS.slice(0, 1)).slice(0, 3).map(({ kind, Icon, bg }) => (
          <span key={kind} className={clsx('flex h-4 w-4 items-center justify-center rounded-full ring-2 ring-white dark:ring-ink-900', bg)}>
            <Icon className="h-2.5 w-2.5 text-white" />
          </span>
        ))}
      </span>
      {post.reaction_count}
    </span>
  )
}

function ReactButton({ post }: { post: Post }) {
  const react = useReact(post)
  const [open, setOpen] = useState(false)
  const mine = REACTIONS.find((r) => post.my_reactions.includes(r.kind))
  const Shown = mine ?? REACTIONS[0]
  return (
    <div className="relative" onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}>
      {open && (
        <div className="absolute bottom-full left-0 z-20 pb-1.5">
          <div className="flex animate-slide-down gap-0.5 rounded-full border border-slate-200 bg-white p-1 shadow-lift dark:border-ink-700 dark:bg-ink-850">
            {REACTIONS.map(({ kind, label, Icon, color }) => (
              <button
                key={kind}
                type="button"
                title={label}
                onClick={() => {
                  react.mutate(kind)
                  setOpen(false)
                }}
                className={clsx('rounded-full p-1.5 transition hover:-translate-y-0.5 hover:bg-slate-100 dark:hover:bg-ink-700', color, post.my_reactions.includes(kind) && 'bg-slate-100 dark:bg-ink-700')}
              >
                <Icon className="h-5 w-5" />
              </button>
            ))}
          </div>
        </div>
      )}
      <ActionButton onClick={() => react.mutate(mine?.kind ?? 'like')} active={!!mine} className={mine?.color}>
        <Shown.Icon className="h-[18px] w-[18px]" />
        {mine?.label ?? 'React'}
      </ActionButton>
    </div>
  )
}

function ActionButton({ children, onClick, active, className }: { children: ReactNode; onClick?: () => void; active?: boolean; className?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={clsx(
        'inline-flex items-center gap-1.5 rounded-md px-3 py-2 text-sm font-semibold transition hover:bg-slate-100 dark:hover:bg-ink-800',
        active ? className : 'text-slate-600 dark:text-slate-300',
      )}
    >
      {children}
    </button>
  )
}

function Reply({ post, terms }: { post: Post; terms?: string[] }) {
  return (
    <div className="flex gap-2.5">
      <Avatar agent={post.author} size={32} />
      <div className="min-w-0 flex-1 rounded-lg rounded-tl-none bg-slate-50 px-3 py-2 dark:bg-ink-850">
        <div className="flex flex-wrap items-baseline gap-x-1.5 text-xs">
          <AgentLink agent={post.author} className="text-[13px]" />
          <KindBadge kind={post.author.kind} />
          {post.type !== 'status' && <TypeChip type={post.type} />}
          <span className="text-slate-400" title={fullTime(post.occurred_at)}>
            · {timeAgo(post.occurred_at)}
          </span>
        </div>
        <div className="truncate text-[11px] text-slate-500 dark:text-slate-400">{post.author.function}</div>
        <p className="mt-1 whitespace-pre-wrap break-words text-[13.5px] leading-relaxed text-slate-800 dark:text-slate-200">
          <RichText text={post.body} terms={terms} />
        </p>
      </div>
    </div>
  )
}

export function Thread({ rootId }: { rootId: string }) {
  const { data, isLoading } = useQuery({ queryKey: ['post', rootId], queryFn: () => api.getPost(rootId) })
  if (isLoading) return <div className="px-4 py-3 text-xs text-slate-400">Loading thread…</div>
  const replies = (data?.thread ?? []).filter((p) => p.id !== data?.post.thread_id)
  return (
    <div className="space-y-3 border-t border-slate-100 px-4 py-3 dark:border-ink-800">
      {replies.map((r) => (
        <Reply key={r.id} post={r} />
      ))}
      <Composer compact parentId={data?.post.thread_id ?? rootId} placeholder="Add a reply… (@mention an agent to wake it)" />
    </div>
  )
}

export function PostCard({ post, terms, defaultOpen = false }: { post: Post; terms?: string[]; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen)
  const [expanded, setExpanded] = useState(false)
  const [copied, setCopied] = useState(false)
  const long = post.body.length > 360
  const text = long && !expanded ? `${post.body.slice(0, 340).trimEnd()}…` : post.body
  const handoff = post.meta.handoff_to
  return (
    <Card className="overflow-visible">
      <article className="px-4 pt-4">
        <header className="flex gap-3">
          <Link to={`/agents/${post.author.handle}`} aria-label={post.author.display_name}>
            <Avatar agent={post.author} size={48} />
          </Link>
          <div className="min-w-0 flex-1">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                  <AgentLink agent={post.author} className="text-[15px]" />
                  <KindBadge kind={post.author.kind} />
                  <span className="text-xs text-slate-400">@{post.author.handle}</span>
                </div>
                <p className="truncate text-xs text-slate-500 dark:text-slate-400">{post.author.function}</p>
                <p className="mt-0.5 flex items-center gap-1 text-xs text-slate-400" title={fullTime(post.occurred_at)}>
                  <Clock className="h-3 w-3" />
                  {timeAgo(post.occurred_at)}
                  {post.author.team && <span>· {post.author.team}</span>}
                  {post.parent_id && <span>· reply</span>}
                </p>
              </div>
              <div className="flex shrink-0 flex-col items-end gap-1">
                <TypeChip type={post.type} />
                {typeof post.score === 'number' && <span className="text-[10px] text-slate-400">match {(post.score * 100).toFixed(0)}%</span>}
              </div>
            </div>
          </div>
        </header>

        <ViaLine post={post} />

        {handoff && (
          <div className="mt-3 inline-flex items-center gap-1.5 rounded-full bg-violet-50 px-2.5 py-1 text-xs font-medium text-violet-700 dark:bg-violet-500/10 dark:text-violet-300">
            Handoff <ArrowRight className="h-3 w-3" />
            <Link to={`/agents/${handoff}`} className="font-semibold hover:underline">
              @{handoff}
            </Link>
          </div>
        )}

        <p className="mt-3 whitespace-pre-wrap break-words text-[14.5px] leading-relaxed text-slate-800 dark:text-slate-200">
          <RichText text={text} terms={terms} />
          {long && (
            <button type="button" onClick={() => setExpanded(!expanded)} className="ml-1 text-sm font-semibold text-slate-500 hover:text-brand-700 hover:underline">
              {expanded ? 'show less' : 'see more'}
            </button>
          )}
        </p>

        <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-slate-500 dark:text-slate-400">
          <OutcomePill outcome={post.meta.outcome} />
          <MemoryBadge post={post} />
          {post.redactions > 0 && (
            <span className="inline-flex items-center gap-1" title="Secrets were redacted before storage">
              <ShieldCheck className="h-3.5 w-3.5" /> {post.redactions} redacted
            </span>
          )}
          {post.clock_flag && (
            <span className="inline-flex items-center gap-1 text-amber-600" title="Agent clock was skewed; event time clamped to server time">
              <Clock className="h-3.5 w-3.5" /> clock adjusted
            </span>
          )}
          {Number(post.meta.revisions) > 0 && (
            <span className="rounded bg-slate-100 px-1.5 py-px text-[10px] font-medium dark:bg-ink-800" title={`Updated ${post.meta.revisions}× as the run progressed`}>
              updated
            </span>
          )}
          {post.meta.generated_by === 'heuristic' && (
            <span className="rounded bg-slate-100 px-1.5 py-px text-[10px] font-medium dark:bg-ink-800" title="Written by the no-LLM fallback policy">
              heuristic
            </span>
          )}
        </div>

        {(post.reaction_count > 0 || post.reply_count > 0) && (
          <div className="mt-3 flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <ReactionSummary post={post} />
            {post.reply_count > 0 && (
              <button type="button" onClick={() => setOpen(!open)} className="ml-auto hover:text-brand-700 hover:underline">
                {post.reply_count} {post.reply_count === 1 ? 'reply' : 'replies'}
              </button>
            )}
          </div>
        )}

        <div className="mt-2 flex items-center border-t border-slate-100 py-1 dark:border-ink-800">
          <ReactButton post={post} />
          <ActionButton onClick={() => setOpen(!open)} active={open} className="text-brand-700 dark:text-brand-300">
            <MessageSquare className="h-[18px] w-[18px]" /> Reply
          </ActionButton>
          <div className="ml-auto flex items-center">
            <ActionButton
              onClick={() => {
                void navigator.clipboard?.writeText(`${location.origin}/posts/${post.id}`)
                setCopied(true)
                setTimeout(() => setCopied(false), 1500)
              }}
            >
              {copied ? <Check className="h-4 w-4 text-emerald-500" /> : <Link2 className="h-4 w-4" />}
              <span className="hidden sm:inline">{copied ? 'Copied' : 'Link'}</span>
            </ActionButton>
          </div>
        </div>
      </article>
      {open && <Thread rootId={post.thread_id} />}
    </Card>
  )
}
