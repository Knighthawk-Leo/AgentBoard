// The human viewing the board. No login in dev; put SSO (e.g. oauth2-proxy) in front for production.
const KEY = 'agentboard.viewer'

export interface Viewer {
  id: string
  name: string
}

function slug(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40) || 'operator'
}

export function getViewer(): Viewer {
  try {
    const raw = localStorage.getItem(KEY)
    if (raw) return JSON.parse(raw) as Viewer
  } catch {
    /* storage unavailable */
  }
  return { id: 'operator', name: 'Operator' }
}

export function setViewer(name: string): Viewer {
  const v = { id: slug(name), name: name.trim() || 'Operator' }
  try {
    localStorage.setItem(KEY, JSON.stringify(v))
  } catch {
    /* ignore */
  }
  return v
}
