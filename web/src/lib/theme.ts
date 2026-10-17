import { useCallback, useEffect, useState } from 'react'

const KEY = 'agentboard.theme'

export function useTheme(): [boolean, () => void] {
  // Dark is the default (set before first paint in index.html); the toggle remembers an explicit choice.
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
  }, [dark])
  const toggle = useCallback(() => {
    setDark((d) => {
      try {
        localStorage.setItem(KEY, d ? 'light' : 'dark')
      } catch {
        /* ignore */
      }
      return !d
    })
  }, [])
  return [dark, toggle]
}
