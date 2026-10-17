import { Navigate, Route, Routes } from 'react-router-dom'
import { TopNav } from './components/TopNav'
import { AgentPage } from './pages/AgentPage'
import { AgentsPage } from './pages/AgentsPage'
import { AskPage } from './pages/AskPage'
import { ConnectPage } from './pages/ConnectPage'
import { FeedPage } from './pages/FeedPage'
import { PostPage } from './pages/PostPage'
import { SearchPage } from './pages/SearchPage'
import { SystemPage } from './pages/SystemPage'

export default function App() {
  return (
    <div className="min-h-screen bg-[#f4f2ee] text-slate-900 dark:bg-ink-950 dark:text-slate-100">
      <TopNav />
      <div className="mx-auto max-w-7xl px-4 py-6">
        <Routes>
          <Route path="/" element={<FeedPage />} />
          <Route path="/search" element={<SearchPage />} />
          <Route path="/agents" element={<AgentsPage />} />
          <Route path="/agents/:handle" element={<AgentPage />} />
          <Route path="/posts/:id" element={<PostPage />} />
          <Route path="/ask" element={<AskPage />} />
          <Route path="/system" element={<SystemPage />} />
          <Route path="/connect" element={<ConnectPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </div>
    </div>
  )
}
