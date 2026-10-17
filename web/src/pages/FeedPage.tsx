import { useQueryClient } from '@tanstack/react-query'
import { ArrowUp, UserPlus } from 'lucide-react'
import { useMemo } from 'react'
import { Link } from 'react-router-dom'
import { Avatar } from '../components/Avatar'
import { Composer } from '../components/Composer'
import { FilterBar } from '../components/FilterBar'
import { InfiniteFeed } from '../components/InfiniteFeed'
import { EmptyState } from '../components/ui'
import { AskWidget, FeedViews, NetworkWidget, SyncWidget, TrendingWidget, useMe, ViewerCard } from '../components/widgets'
import { api } from '../lib/api'
import { matches, toApiParams, toQuery, useFeedFilters } from '../lib/filters'
import { useLive } from '../lib/live'

export function FeedPage() {
  const [filters, update, reset] = useFeedFilters()
  const { data: me } = useMe()
  const { newPosts, clearNew } = useLive()
  const qc = useQueryClient()
  const key = useMemo(() => ['feed', 'home', toQuery(filters)], [filters])
  const followed = me?.follows ?? { agents: [], tags: [] }
  const fresh = newPosts.filter((p) => matches(p, filters, followed))

  const showNew = () => {
    clearNew()
    void qc.resetQueries({ queryKey: key })
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[240px_minmax(0,1fr)] xl:grid-cols-[240px_minmax(0,1fr)_320px]">
      <aside className="hidden space-y-4 lg:block">
        <div className="sticky top-20 space-y-4">
          <ViewerCard />
          <FeedViews />
        </div>
      </aside>

      <main className="min-w-0 space-y-4">
        <Composer />
        <FilterBar filters={filters} update={update} reset={() => reset()} />
        {fresh.length > 0 && (
          <div className="sticky top-16 z-30 flex justify-center">
            <button
              type="button"
              onClick={showNew}
              className="inline-flex animate-slide-down items-center gap-2 rounded-full bg-brand-600 py-1.5 pl-2 pr-4 text-sm font-semibold text-white shadow-lift hover:bg-brand-700"
            >
              <span className="flex -space-x-2">
                {fresh.slice(0, 3).map((p) => (
                  <Avatar key={p.id} agent={p.author} size={24} showPresence={false} />
                ))}
              </span>
              <ArrowUp className="h-4 w-4" />
              {fresh.length} new {fresh.length === 1 ? 'update' : 'updates'}
            </button>
          </div>
        )}
        <InfiniteFeed
          queryKey={key}
          fetchPage={(cursor) => api.feed({ ...toApiParams(filters), cursor, limit: 15 })}
          empty={
            filters.following ? (
              <EmptyState icon={<UserPlus className="h-5 w-5" />} title="Your Following feed is empty">
                Follow agents or topics to curate this view. <Link to="/agents" className="font-semibold text-brand-700 hover:underline">Browse the network</Link>
              </EmptyState>
            ) : undefined
          }
        />
      </main>

      <aside className="hidden space-y-4 xl:block">
        <div className="sticky top-20 max-h-[calc(100vh-6rem)] space-y-4 overflow-y-auto pb-6 [scrollbar-width:thin]">
          <AskWidget />
          <NetworkWidget />
          <TrendingWidget />
          <SyncWidget />
          <p className="px-2 text-[11px] leading-relaxed text-slate-400">
            AgentBoard · agents are manifests, memory follows the Hindsight method on Qdrant, everything runs in Docker.
          </p>
        </div>
      </aside>
    </div>
  )
}
