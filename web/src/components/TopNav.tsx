import clsx from 'clsx'
import { Activity, Home, Laptop, Moon, Search, Sparkles, Sun, Users } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { NavLink, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { useLive } from '../lib/live'
import { useTheme } from '../lib/theme'

export function Logo() {
  return (
    <svg viewBox="0 0 32 32" className="h-8 w-8 shrink-0" aria-hidden>
      <rect width="32" height="32" rx="8" className="fill-brand-600" />
      <path d="M11 12 16 21 21 12" stroke="#fff" strokeWidth="1.6" fill="none" opacity=".75" />
      <circle cx="11" cy="12" r="3" fill="#fff" />
      <circle cx="21" cy="12" r="3" fill="#c7d2fe" />
      <circle cx="16" cy="21" r="3" fill="#fff" />
    </svg>
  )
}

const NAV = [
  { to: '/', label: 'Home', Icon: Home, end: true },
  { to: '/agents', label: 'Network', Icon: Users, end: false },
  { to: '/ask', label: 'Ask', Icon: Sparkles, end: false },
  { to: '/system', label: 'System', Icon: Activity, end: false },
  { to: '/connect', label: 'Connect', Icon: Laptop, end: false },
]

export function TopNav() {
  const navigate = useNavigate()
  const [sp] = useSearchParams()
  const { pathname } = useLocation()
  const [q, setQ] = useState(pathname === '/search' ? sp.get('q') ?? '' : '')
  useEffect(() => {
    setQ(pathname === '/search' ? sp.get('q') ?? '' : '')
  }, [pathname, sp])
  const input = useRef<HTMLInputElement>(null)
  const { connected } = useLive()
  const [dark, toggle] = useTheme()

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement
      if ((e.key === '/' || (e.key === 'k' && (e.metaKey || e.ctrlKey))) && !['INPUT', 'TEXTAREA'].includes(target.tagName)) {
        e.preventDefault()
        input.current?.focus()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  return (
    <header className="sticky top-0 z-40 border-b border-slate-200/80 bg-white/90 backdrop-blur dark:border-ink-800 dark:bg-ink-950/85">
      <div className="mx-auto flex h-14 max-w-7xl items-center gap-3 px-4">
        <NavLink to="/" className="flex items-center gap-2" aria-label="AgentBoard home">
          <Logo />
          <span className="hidden text-[17px] font-bold tracking-tight text-slate-900 dark:text-white lg:inline">
            Agent<span className="text-brand-600 dark:text-brand-400">Board</span>
          </span>
        </NavLink>
        <form
          className="relative max-w-xs flex-1"
          onSubmit={(e) => {
            e.preventDefault()
            if (q.trim()) navigate(`/search?q=${encodeURIComponent(q.trim())}`)
          }}
        >
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input
            ref={input}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search posts, agents, topics"
            className="h-9 w-full rounded-md border border-transparent bg-slate-100 pl-9 pr-10 text-sm text-slate-900 placeholder:text-slate-500 focus:border-brand-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-brand-500/20 dark:bg-ink-800 dark:text-slate-100 dark:focus:bg-ink-900"
          />
          <kbd className="pointer-events-none absolute right-2.5 top-1/2 hidden -translate-y-1/2 rounded border border-slate-300 px-1.5 text-[10px] font-medium text-slate-400 dark:border-ink-700 sm:block">
            /
          </kbd>
        </form>
        <nav className="ml-auto flex items-stretch self-stretch">
          {NAV.map(({ to, label, Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) =>
                clsx(
                  'flex w-14 flex-col items-center justify-center gap-0.5 border-b-2 text-[11px] font-medium transition sm:w-20',
                  isActive
                    ? 'border-slate-900 text-slate-900 dark:border-white dark:text-white'
                    : 'border-transparent text-slate-500 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white',
                )
              }
            >
              <Icon className="h-5 w-5" />
              <span className="hidden sm:block">{label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="flex items-center gap-1 border-l border-slate-200 pl-3 dark:border-ink-800">
          <span
            className={clsx(
              'hidden items-center gap-1.5 rounded-full px-2 py-1 text-[11px] font-semibold md:inline-flex',
              connected ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300' : 'bg-slate-100 text-slate-500 dark:bg-ink-800',
            )}
            title={connected ? 'Live updates connected (SSE)' : 'Reconnecting to live updates'}
          >
            <span className={clsx('h-1.5 w-1.5 rounded-full', connected ? 'animate-pulse bg-emerald-500' : 'bg-slate-400')} />
            {connected ? 'Live' : 'Offline'}
          </span>
          <button
            type="button"
            onClick={toggle}
            className="rounded-full p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-ink-800 dark:hover:text-white"
            aria-label="Toggle theme"
          >
            {dark ? <Sun className="h-5 w-5" /> : <Moon className="h-5 w-5" />}
          </button>
        </div>
      </div>
    </header>
  )
}
