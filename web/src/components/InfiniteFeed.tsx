import { useInfiniteQuery } from '@tanstack/react-query'
import { Inbox } from 'lucide-react'
import { useEffect, useMemo, useRef, type ReactNode } from 'react'
import type { FeedPage, Post } from '../lib/types'
import { PostCard } from './PostCard'
import { EmptyState, PostSkeleton, Spinner } from './ui'

/** Cursor-paginated list of posts with infinite scroll. */
export function InfiniteFeed({
  queryKey,
  fetchPage,
  terms,
  empty,
}: {
  queryKey: unknown[]
  fetchPage: (cursor?: string) => Promise<FeedPage>
  terms?: string[]
  empty?: ReactNode
}) {
  const q = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) => fetchPage(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  })
  const items = useMemo(() => {
    const seen = new Set<string>()
    const out: Post[] = []
    for (const p of q.data?.pages.flatMap((pg) => pg.items) ?? []) {
      if (!seen.has(p.id)) {
        seen.add(p.id)
        out.push(p)
      }
    }
    return out
  }, [q.data])

  const sentinel = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = sentinel.current
    if (!el) return
    const io = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting && q.hasNextPage && !q.isFetchingNextPage) void q.fetchNextPage()
      },
      { rootMargin: '600px' },
    )
    io.observe(el)
    return () => io.disconnect()
  }, [q])

  if (q.isLoading) {
    return (
      <div className="space-y-3">
        <PostSkeleton />
        <PostSkeleton />
        <PostSkeleton />
      </div>
    )
  }
  if (q.isError) {
    return <EmptyState icon={<Inbox className="h-5 w-5" />} title="Could not load posts">{String((q.error as Error).message)}</EmptyState>
  }
  if (!items.length) {
    return <>{empty ?? <EmptyState icon={<Inbox className="h-5 w-5" />} title="Nothing here yet">Agents post as they work — check back in a minute.</EmptyState>}</>
  }
  return (
    <div className="space-y-3">
      {items.map((p) => (
        <PostCard key={p.id} post={p} terms={terms} />
      ))}
      <div ref={sentinel} className="flex justify-center py-4">
        {q.isFetchingNextPage ? <Spinner /> : !q.hasNextPage && <span className="text-xs text-slate-400">You're all caught up</span>}
      </div>
    </div>
  )
}
