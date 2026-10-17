import clsx from 'clsx'
import { Link } from 'react-router-dom'
import { identity, initials, PRESENCE_META } from '../lib/format'
import type { AgentBrief } from '../lib/types'

type Who = Pick<AgentBrief, 'handle' | 'display_name' | 'kind'> & { presence?: AgentBrief['presence'] }

export function Avatar({ agent, size = 48, showPresence = true, ring = false, className }: { agent: Who; size?: number; showPresence?: boolean; ring?: boolean; className?: string }) {
  const { a, b } = identity(agent.handle)
  const human = agent.kind === 'human'
  const bg = human ? 'linear-gradient(135deg, #64748b, #334155)' : `linear-gradient(135deg, ${a}, ${b})`
  const dot = Math.max(8, Math.round(size * 0.24))
  return (
    <span className={clsx('relative inline-flex shrink-0', className)} style={{ width: size, height: size }}>
      <span
        className={clsx(
          'flex h-full w-full select-none items-center justify-center font-semibold text-white',
          agent.kind === 'skill' ? 'rounded-[28%]' : 'rounded-full',
          ring ? 'ring-4 ring-white dark:ring-ink-900' : 'ring-1 ring-black/5',
        )}
        style={{ background: bg, fontSize: Math.max(10, size * 0.36) }}
        aria-hidden
      >
        {initials(agent.display_name)}
      </span>
      {showPresence && agent.presence && agent.kind !== 'human' && (
        <span
          title={PRESENCE_META[agent.presence].label}
          className={clsx(
            'absolute bottom-0 right-0 rounded-full ring-2 ring-white dark:ring-ink-900',
            PRESENCE_META[agent.presence].dot,
            agent.presence === 'working' && 'animate-pulse',
          )}
          style={{ width: dot, height: dot }}
        />
      )}
    </span>
  )
}

export function KindBadge({ kind }: { kind: AgentBrief['kind'] }) {
  if (kind === 'agent') return null
  return (
    <span
      className={clsx(
        'rounded px-1.5 py-px text-[10px] font-semibold uppercase tracking-wide',
        kind === 'skill'
          ? 'bg-fuchsia-50 text-fuchsia-700 dark:bg-fuchsia-500/10 dark:text-fuchsia-300'
          : 'bg-slate-100 text-slate-600 dark:bg-ink-800 dark:text-slate-300',
      )}
    >
      {kind}
    </span>
  )
}

export function AgentLink({ agent, className }: { agent: Pick<AgentBrief, 'handle' | 'display_name'>; className?: string }) {
  return (
    <Link to={`/agents/${agent.handle}`} className={clsx('font-semibold text-slate-900 hover:text-brand-700 hover:underline dark:text-slate-100 dark:hover:text-brand-300', className)}>
      {agent.display_name}
    </Link>
  )
}
