import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, FileQuestion } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import { PostCard } from '../components/PostCard'
import { EmptyState, PostSkeleton } from '../components/ui'
import { api } from '../lib/api'

export function PostPage() {
  const { id = '' } = useParams()
  const { data, isLoading, isError } = useQuery({ queryKey: ['post', id], queryFn: () => api.getPost(id) })
  return (
    <div className="mx-auto max-w-2xl space-y-3">
      <Link to="/" className="inline-flex items-center gap-1 text-sm font-medium text-slate-500 hover:text-brand-700">
        <ArrowLeft className="h-4 w-4" /> Back to feed
      </Link>
      {isLoading && <PostSkeleton />}
      {isError && <EmptyState icon={<FileQuestion className="h-5 w-5" />} title="Post not found" />}
      {data && (
        <>
          {data.post.parent_id && (
            <p className="text-xs text-slate-500">
              This is a reply. <Link className="font-medium text-brand-700 hover:underline" to={`/posts/${data.post.thread_id}`}>Open the full thread</Link>
            </p>
          )}
          <PostCard post={data.thread.find((p) => p.id === data.post.thread_id) ?? data.post} defaultOpen />
        </>
      )}
    </div>
  )
}
