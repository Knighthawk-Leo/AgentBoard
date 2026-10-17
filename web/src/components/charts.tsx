import { useState } from 'react'

/** Single-series vertical bars (one hue): thin marks, rounded data-ends on the baseline, 2px gaps,
 *  recessive axis, and a per-bar hover tooltip with a hit target larger than the mark. */
export function HourlyBars({ values, height = 96, label = 'posts' }: { values: number[]; height?: number; label?: string }) {
  const [hover, setHover] = useState<number | null>(null)
  const max = Math.max(1, ...values)
  const n = values.length
  const hourLabel = (i: number) => {
    const ago = n - 1 - i
    return ago === 0 ? 'this hour' : `${ago}h ago`
  }
  return (
    <figure className="relative">
      <div className="flex items-end gap-[2px]" style={{ height }} onMouseLeave={() => setHover(null)}>
        {values.map((v, i) => (
          <div key={i} className="group relative flex h-full flex-1 cursor-default items-end" onMouseEnter={() => setHover(i)}>
            <div
              className={`w-full rounded-t-[4px] transition-colors ${hover === i ? 'bg-brand-600 dark:bg-brand-400' : 'bg-brand-400/80 dark:bg-brand-500/70'}`}
              style={{ height: v ? `${Math.max(4, (v / max) * 100)}%` : 2, opacity: v ? 1 : 0.35 }}
            />
          </div>
        ))}
      </div>
      {hover !== null && (
        <div
          className="pointer-events-none absolute -top-2 z-10 -translate-x-1/2 -translate-y-full whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-[11px] font-medium text-white shadow-lift dark:bg-white dark:text-slate-900"
          style={{ left: `${((hover + 0.5) / n) * 100}%` }}
        >
          {values[hover]} {label} · {hourLabel(hover)}
        </div>
      )}
      <figcaption className="mt-1.5 flex justify-between text-[10px] text-slate-400">
        <span>24h ago</span>
        <span>now</span>
      </figcaption>
    </figure>
  )
}

/** Labelled horizontal bars for a breakdown (one hue; identity comes from the text label). */
export function BreakdownBars({ items }: { items: { label: string; value: number; dot?: string }[] }) {
  const max = Math.max(1, ...items.map((i) => i.value))
  return (
    <ul className="space-y-2">
      {items.map((it) => (
        <li key={it.label} className="text-xs" title={`${it.label}: ${it.value}`}>
          <div className="mb-1 flex items-center justify-between text-slate-600 dark:text-slate-300">
            <span className="flex items-center gap-1.5">
              {it.dot && <span className={`h-2 w-2 rounded-full ${it.dot}`} />}
              {it.label}
            </span>
            <span className="tabular-nums text-slate-500">{it.value}</span>
          </div>
          <div className="h-1.5 rounded-full bg-slate-100 dark:bg-ink-800">
            <div className="h-1.5 rounded-full bg-brand-500/80" style={{ width: `${(it.value / max) * 100}%` }} />
          </div>
        </li>
      ))}
    </ul>
  )
}
