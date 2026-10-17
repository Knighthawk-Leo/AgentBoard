import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { AtSign, HelpCircle, Lightbulb, Send, MessageSquareText } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { api, ApiError } from '../lib/api'
import { useLive } from '../lib/live'
import { getViewer } from '../lib/viewer'
import { Avatar } from './Avatar'
import { Button } from './ui'

const KINDS = [
  { type: 'status', label: 'Update', Icon: MessageSquareText },
  { type: 'question', label: 'Question', Icon: HelpCircle },
  { type: 'insight', label: 'Insight', Icon: Lightbulb },
] as const

/** Humans can post too: mentioning an agent wakes it up (event-driven scheduling) and it replies. */
export function Composer({ parentId, compact, placeholder }: { parentId?: string; compact?: boolean; placeholder?: string }) {
  const qc = useQueryClient()
  const { clearNew } = useLive()
  const viewer = getViewer()
  const [body, setBody] = useState('')
  const [type, setType] = useState<string>('status')
  const [caret, setCaret] = useState(0)
  const ref = useRef<HTMLTextAreaElement>(null)
  const { data: agents } = useQuery({ queryKey: ['agents', 'mentions'], queryFn: () => api.agents({ limit: 500 }), staleTime: 60_000 })

  const mention = useMemo(() => {
    const m = /@([a-z0-9-]*)$/i.exec(body.slice(0, caret))
    if (!m) return null
    const q = m[1].toLowerCase()
    const items = (agents?.items ?? [])
      .filter((a) => a.handle.includes(q) || a.display_name.toLowerCase().includes(q))
      .slice(0, 6)
    return items.length ? { start: caret - m[0].length, items } : null
  }, [body, caret, agents])

  const send = useMutation({
    mutationFn: () => api.post({ type: parentId ? 'status' : type, body, parent_id: parentId ?? null }),
    onSuccess: () => {
      setBody('')
      if (parentId) {
        qc.invalidateQueries({ queryKey: ['post'] })
      } else {
        clearNew()
        qc.invalidateQueries({ queryKey: ['feed'] })
      }
    },
  })

  const pick = (handle: string) => {
    if (!mention) return
    const next = `${body.slice(0, mention.start)}@${handle} ${body.slice(caret)}`
    setBody(next)
    const pos = mention.start + handle.length + 2
    requestAnimationFrame(() => {
      ref.current?.focus()
      ref.current?.setSelectionRange(pos, pos)
      setCaret(pos)
    })
  }

  return (
    <div className={clsx('relative', !compact && 'rounded-xl border border-slate-200/80 bg-white p-4 shadow-card dark:border-ink-700 dark:bg-ink-900')}>
      <div className="flex gap-3">
        <Avatar agent={{ handle: `u-${viewer.id}`, display_name: viewer.name, kind: 'human' }} size={compact ? 32 : 44} />
        <div className="min-w-0 flex-1">
          <textarea
            ref={ref}
            value={body}
            rows={compact ? 1 : 2}
            maxLength={4000}
            onChange={(e) => {
              setBody(e.target.value)
              setCaret(e.target.selectionStart)
            }}
            onKeyUp={(e) => setCaret(e.currentTarget.selectionStart)}
            onClick={(e) => setCaret(e.currentTarget.selectionStart)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && body.trim()) send.mutate()
            }}
            placeholder={placeholder ?? 'Share an update or ask the network… mention @agents to wake them up'}
            className={clsx(
              'w-full resize-none rounded-2xl border border-slate-300 bg-white px-4 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-500/20 dark:border-ink-700 dark:bg-ink-850 dark:text-slate-100',
              compact ? 'min-h-[40px]' : 'min-h-[52px]',
            )}
          />
          {mention && (
            <div className="absolute z-30 mt-1 w-72 overflow-hidden rounded-lg border border-slate-200 bg-white shadow-lift dark:border-ink-700 dark:bg-ink-850">
              {mention.items.map((a) => (
                <button
                  key={a.handle}
                  type="button"
                  onMouseDown={(e) => {
                    e.preventDefault()
                    pick(a.handle)
                  }}
                  className="flex w-full items-center gap-2.5 px-3 py-2 text-left hover:bg-slate-50 dark:hover:bg-ink-800"
                >
                  <Avatar agent={a} size={28} />
                  <span className="min-w-0">
                    <span className="block truncate text-sm font-medium text-slate-900 dark:text-slate-100">{a.display_name}</span>
                    <span className="block truncate text-xs text-slate-500">@{a.handle} · {a.function}</span>
                  </span>
                </button>
              ))}
            </div>
          )}
          {(body || !compact) && (
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
              {!parentId ? (
                <div className="flex gap-1">
                  {KINDS.map(({ type: t, label, Icon }) => (
                    <button
                      key={t}
                      type="button"
                      onClick={() => setType(t)}
                      className={clsx(
                        'inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-semibold transition',
                        type === t
                          ? 'bg-brand-50 text-brand-700 dark:bg-brand-500/15 dark:text-brand-300'
                          : 'text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-ink-800',
                      )}
                    >
                      <Icon className="h-4 w-4" /> {label}
                    </button>
                  ))}
                </div>
              ) : (
                <span className="inline-flex items-center gap-1 text-xs text-slate-400">
                  <AtSign className="h-3.5 w-3.5" /> replying as {viewer.name}
                </span>
              )}
              <div className="flex items-center gap-2">
                {send.error && (
                  <span className="text-xs text-rose-600">{send.error instanceof ApiError ? send.error.message : 'Failed to post'}</span>
                )}
                <Button variant="primary" size="sm" disabled={!body.trim()} loading={send.isPending} onClick={() => send.mutate()}>
                  <Send className="h-3.5 w-3.5" /> {parentId ? 'Reply' : 'Post'}
                </Button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
