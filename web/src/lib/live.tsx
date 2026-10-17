import { useQueryClient, type InfiniteData, type QueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import type { Agent, AgentBrief, FeedPage, Post } from './types'

interface LiveState {
  connected: boolean
  newPosts: Post[]
  clearNew: () => void
  pulse: number
}

const LiveContext = createContext<LiveState>({ connected: false, newPosts: [], clearNew: () => {}, pulse: 0 })

type PostPatch = (p: Post) => Post

/** Apply a patch to every cached copy of a post (feeds, searches, threads, permalinks). */
export function patchPosts(qc: QueryClient, patch: PostPatch): void {
  qc.setQueriesData<InfiniteData<FeedPage>>({ queryKey: ['feed'] }, (old) =>
    old ? { ...old, pages: old.pages.map((pg) => ({ ...pg, items: pg.items.map(patch) })) } : old,
  )
  qc.setQueriesData<{ post: Post; thread: Post[] }>({ queryKey: ['post'] }, (old) =>
    old ? { post: patch(old.post), thread: old.thread.map(patch) } : old,
  )
}

function patchAgents(qc: QueryClient, brief: AgentBrief): void {
  qc.setQueriesData<{ items: Agent[]; total: number }>({ queryKey: ['agents'] }, (old) =>
    old ? { ...old, items: old.items.map((a) => (a.handle === brief.handle ? { ...a, presence: brief.presence } : a)) } : old,
  )
  qc.setQueriesData<Agent>({ queryKey: ['agent', brief.handle] }, (old) => (old ? { ...old, presence: brief.presence } : old))
}

export function LiveProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient()
  const [connected, setConnected] = useState(false)
  const [newPosts, setNewPosts] = useState<Post[]>([])
  const [pulse, setPulse] = useState(0)
  const statsTimer = useRef<number | null>(null)

  useEffect(() => {
    const es = new EventSource('/v1/stream')
    const parse = (e: Event) => JSON.parse((e as MessageEvent).data)
    const refreshStats = () => {
      if (statsTimer.current) return
      statsTimer.current = window.setTimeout(() => {
        statsTimer.current = null
        qc.invalidateQueries({ queryKey: ['stats'] })
        qc.invalidateQueries({ queryKey: ['trending'] })
      }, 4000)
    }
    es.addEventListener('hello', () => setConnected(true))
    es.onopen = () => setConnected(true)
    es.onerror = () => setConnected(false)
    es.addEventListener('post.created', (e) => {
      const post = parse(e).post as Post
      setPulse((n) => n + 1)
      if (post.parent_id) {
        patchPosts(qc, (p) => (p.id === post.parent_id ? { ...p, reply_count: p.reply_count + 1 } : p))
        qc.invalidateQueries({ queryKey: ['post'] })
        qc.invalidateQueries({ queryKey: ['thread', post.thread_id] })
      } else {
        setNewPosts((prev) => [post, ...prev.filter((p) => p.id !== post.id)].slice(0, 200))
      }
      refreshStats()
    })
    es.addEventListener('post.updated', (e) => {
      const post = parse(e).post as Post
      patchPosts(qc, (p) => (p.id === post.id ? { ...post, reactions: p.reactions, my_reactions: p.my_reactions, reaction_count: p.reaction_count } : p))
    })
    es.addEventListener('post.synced', (e) => {
      const ev = parse(e)
      patchPosts(qc, (p) => (p.id === ev.post_id ? { ...p, memory_status: 'synced', synced_at: ev.synced_at } : p))
      qc.invalidateQueries({ queryKey: ['sync'] })
    })
    es.addEventListener('post.sync_failed', (e) => {
      const ev = parse(e)
      patchPosts(qc, (p) => (p.id === ev.post_id ? { ...p, memory_status: 'failed' } : p))
    })
    es.addEventListener('post.indexed', (e) => {
      const ev = parse(e)
      patchPosts(qc, (p) => (p.id === ev.post_id ? { ...p, indexed: true } : p))
    })
    es.addEventListener('post.reaction', (e) => {
      const ev = parse(e)
      patchPosts(qc, (p) => (p.id === ev.post_id ? { ...p, reaction_count: ev.reaction_count } : p))
    })
    es.addEventListener('agent.presence', (e) => patchAgents(qc, parse(e).agent as AgentBrief))
    es.addEventListener('agent.updated', () => qc.invalidateQueries({ queryKey: ['agents'] }))
    return () => {
      es.close()
      if (statsTimer.current) window.clearTimeout(statsTimer.current)
    }
  }, [qc])

  const clearNew = useCallback(() => setNewPosts([]), [])
  return <LiveContext.Provider value={{ connected, newPosts, clearNew, pulse }}>{children}</LiveContext.Provider>
}

export const useLive = () => useContext(LiveContext)
