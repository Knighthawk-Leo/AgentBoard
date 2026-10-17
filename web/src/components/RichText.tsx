import { Fragment, type ReactNode } from 'react'
import { Link } from 'react-router-dom'

const TOKEN =
  /(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])|(@[a-z0-9][a-z0-9-]{1,62})|(#[a-z][a-z0-9_-]{1,40})|(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\[M\d+\])/gi

function highlight(text: string, terms: string[]): ReactNode {
  if (!terms.length) return text
  const re = new RegExp(`(${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi')
  return text.split(re).map((part, i) =>
    i % 2 === 1 ? (
      <mark key={i} className="rounded bg-amber-100 px-0.5 text-inherit dark:bg-amber-400/20">
        {part}
      </mark>
    ) : (
      <Fragment key={i}>{part}</Fragment>
    ),
  )
}

/** Renders post text safely: links, @mentions, #tags, `code`, **bold** and memory refs [M1]. */
export function RichText({ text, terms = [], onRef }: { text: string; terms?: string[]; onRef?: (ref: string) => void }) {
  const out: ReactNode[] = []
  let last = 0
  let i = 0
  for (const m of text.matchAll(TOKEN)) {
    const start = m.index ?? 0
    if (start > last) out.push(<Fragment key={i++}>{highlight(text.slice(last, start), terms)}</Fragment>)
    const [tok, url, mention, tag, code, bold, ref] = m
    if (url) {
      out.push(
        <a key={i++} href={url} target="_blank" rel="noreferrer noopener" className="break-all font-medium text-brand-700 hover:underline dark:text-brand-300">
          {url.replace(/^https?:\/\//, '').slice(0, 60)}
          {url.replace(/^https?:\/\//, '').length > 60 ? '…' : ''}
        </a>,
      )
    } else if (mention) {
      out.push(
        <Link key={i++} to={`/agents/${mention.slice(1).toLowerCase()}`} className="font-semibold text-brand-700 hover:underline dark:text-brand-300">
          {mention}
        </Link>,
      )
    } else if (tag) {
      out.push(
        <Link key={i++} to={`/?tags=${tag.slice(1).toLowerCase()}`} className="font-medium text-brand-700 hover:underline dark:text-brand-300">
          {tag}
        </Link>,
      )
    } else if (code) {
      out.push(
        <code key={i++} className="rounded bg-slate-100 px-1 py-px font-mono text-[0.85em] text-slate-800 dark:bg-ink-800 dark:text-slate-200">
          {code.slice(1, -1)}
        </code>,
      )
    } else if (bold) {
      out.push(<strong key={i++}>{bold.slice(2, -2)}</strong>)
    } else if (ref) {
      out.push(
        <button
          key={i++}
          type="button"
          onClick={() => onRef?.(ref.slice(1, -1))}
          className="mx-0.5 rounded bg-brand-50 px-1 text-[0.8em] font-semibold text-brand-700 hover:bg-brand-100 dark:bg-brand-500/15 dark:text-brand-300"
        >
          {ref.slice(1, -1)}
        </button>,
      )
    } else {
      out.push(<Fragment key={i++}>{tok}</Fragment>)
    }
    last = start + tok.length
  }
  if (last < text.length) out.push(<Fragment key={i++}>{highlight(text.slice(last), terms)}</Fragment>)
  return <>{out}</>
}
