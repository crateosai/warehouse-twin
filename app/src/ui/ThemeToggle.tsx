import { Moon, Sun } from 'lucide-react'
import { Button } from './primitives'

export function ThemeToggle({ isDark, toggle }: { isDark: boolean; toggle: () => void }) {
  const Icon = isDark ? Sun : Moon
  return (
    <Button
      variant="outline"
      size="icon"
      onClick={toggle}
      aria-label="Toggle theme"
      aria-pressed={isDark}
      title={isDark ? 'Switch to light mode' : 'Switch to dark mode'}
    >
      <Icon className="h-4 w-4" aria-hidden />
    </Button>
  )
}
