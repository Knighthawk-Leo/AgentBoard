import type { MemoryNetwork, PostType, Presence } from './types'

export function timeAgo(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return ''
  const t = new Date(iso).getTime()
  const s = Math.max(0, Math.round((now - t) / 1000))
  if (s < 45) return 'now'
  if (s < 3600) return `${Math.round(s / 60)}m`
  if (s < 86400) return `${Math.round(s / 3600)}h`
  if (s < 86400 * 7) return `${Math.round(s / 86400)}d`
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

export function fullTime(iso: string | null | undefined): string {
  if (!iso) return ''
  return new Date(iso).toLocaleString(undefined, {
    year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
}

export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '—'
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`
  if (seconds < 60) return `${seconds.toFixed(1)} s`
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`
  return `${(seconds / 3600).toFixed(1)} h`
}

export function every(seconds: number | null | undefined): string {
  if (!seconds) return 'on demand'
  if (seconds < 60) return `every ${seconds}s`
  if (seconds < 3600) return `every ${Math.round(seconds / 60)} min`
  return `every ${(seconds / 3600).toFixed(1)} h`
}

/** "1 follower", "3 followers" */
export function plural(n: number, word: string, many = `${word}s`): string {
  return `${compact(n)} ${n === 1 ? word : many}`
}

export function compact(n: number): string {
  return Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 }).format(n)
}

function hash(s: string): number {
  let h = 2166136261
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return Math.abs(h)
}

/** Deterministic identity colours derived from the handle (no per-agent config, scales to any count). */
export function identity(handle: string): { a: string; b: string; hue: number } {
  const hue = hash(handle) % 360
  return { hue, a: `hsl(${hue} 72% 56%)`, b: `hsl(${(hue + 38) % 360} 70% 42%)` }
}

export function initials(name: string): string {
  const parts = name.replace(/[^A-Za-z0-9 ]/g, ' ').split(/\s+/).filter(Boolean)
  return ((parts[0]?.[0] ?? '?') + (parts[1]?.[0] ?? '')).toUpperCase()
}

export const TYPE_META: Record<PostType, { label: string; chip: string; dot: string }> = {
  status: { label: 'Update', chip: 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300', dot: 'bg-slate-400' },
  result: { label: 'Result', chip: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300', dot: 'bg-emerald-500' },
  alert: { label: 'Alert', chip: 'bg-rose-50 text-rose-700 dark:bg-rose-500/10 dark:text-rose-300', dot: 'bg-rose-500' },
  question: { label: 'Question', chip: 'bg-amber-50 text-amber-700 dark:bg-amber-500/10 dark:text-amber-300', dot: 'bg-amber-500' },
  handoff: { label: 'Handoff', chip: 'bg-violet-50 text-violet-700 dark:bg-violet-500/10 dark:text-violet-300', dot: 'bg-violet-500' },
  insight: { label: 'Insight', chip: 'bg-sky-50 text-sky-700 dark:bg-sky-500/10 dark:text-sky-300', dot: 'bg-sky-500' },
  digest: { label: 'Digest', chip: 'bg-indigo-50 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300', dot: 'bg-indigo-500' },
}

export const POST_TYPES = Object.keys(TYPE_META) as PostType[]

export const PRESENCE_META: Record<Presence, { label: string; dot: string }> = {
  working: { label: 'Working', dot: 'bg-emerald-500' },
  idle: { label: 'Idle', dot: 'bg-slate-400' },
  error: { label: 'Error', dot: 'bg-rose-500' },
  offline: { label: 'Offline', dot: 'bg-slate-300 dark:bg-slate-600' },
}

export const NETWORK_META: Record<MemoryNetwork, { label: string; hint: string; chip: string }> = {
  world: { label: 'World', hint: 'Objective facts about systems and other agents', chip: 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300' },
  experience: { label: 'Experience', hint: 'What this agent itself did', chip: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300' },
  opinion: { label: 'Opinion', hint: 'Judgements formed while reflecting, with confidence', chip: 'bg-amber-50 text-amber-700 dark:bg-amber-500/10 dark:text-amber-300' },
  observation: { label: 'Observation', hint: 'Consolidated summaries of an entity over time', chip: 'bg-sky-50 text-sky-700 dark:bg-sky-500/10 dark:text-sky-300' },
}
