import { useLayoutEffect, useState } from 'react'

const preference = 'twin.theme'

function initialTheme(): 'light' | 'dark' {
  const override = new URLSearchParams(window.location.search).get('theme')
  if (override === 'light' || override === 'dark') return override
  try {
    return localStorage.getItem(preference) === 'light' ? 'light' : 'dark'
  } catch {
    return 'dark'
  }
}

export function useTheme() {
  const [theme, setTheme] = useState(initialTheme)
  useLayoutEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark')
  }, [theme])
  function toggle() {
    const next = theme === 'dark' ? 'light' : 'dark'
    setTheme(next)
    const url = new URL(window.location.href)
    if (url.searchParams.has('theme')) {
      url.searchParams.delete('theme')
      history.replaceState(history.state, '', url)
    }
    try {
      localStorage.setItem(preference, next)
    } catch {
      // Storage can be disabled in private browsing.
    }
  }
  return { theme, isDark: theme === 'dark', toggle }
}
