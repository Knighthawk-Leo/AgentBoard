import { useCallback, useEffect, useState } from 'react'

const KEY = 'agentboard.theme'

export function useTheme(): [boolean, () => void] {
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
