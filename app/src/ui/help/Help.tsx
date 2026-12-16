import { useEffect, useRef, useState } from 'react'
import { CircleHelp, X } from 'lucide-react'
import { Button } from '../primitives'
import { agentBrief, guides, matchesGuide, type Guide } from '../../help'

type Props = { screen: keyof typeof guides; onOpen?: () => void; mode?: string }

function AgentAction({ topic, screen, mode }: { topic: Guide } & Props) {
  const [result, setResult] = useState<'copied' | 'manual'>()
  const brief = agentBrief(topic, screen, mode)
  async function copy() {
    try {
      await navigator.clipboard.writeText(brief)
      setResult('copied')
    } catch {
      setResult('manual')
    }
  }
  return (
    <>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button size="sm" onClick={copy}>
          Copy for my agent
        </Button>
        <details className="w-full">
          <summary className="cursor-pointer text-xs text-muted-foreground">Preview agent instructions</summary>
          <pre className="mt-2 whitespace-pre-wrap break-words rounded-lg bg-muted p-3 text-xs">{brief}</pre>
        </details>
      </div>
      {result === 'copied' && (
        <p role="status" className="mt-2 text-xs">
          Copied. Paste into your agent. No warehouse files or private links included.
        </p>
      )}
      {result === 'manual' && (
        <textarea
          aria-label="Agent instructions"
          className="mt-2 w-full bg-background p-2"
          rows={6}
          readOnly
          value={brief}
          onFocus={(event) => event.target.select()}
        />
      )}
    </>
  )
}

export function Help({ screen, onOpen, mode }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [query, setQuery] = useState('')
  const [missing, setMissing] = useState(false)
  const topics = guides[screen].filter((topic) => matchesGuide(topic, query))

  function open() {
    onOpen?.()
    dialog.current?.showModal()
    dialog.current?.querySelector('input')?.focus()
  }

  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if (
        event.key !== '?' ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        event.repeat ||
        document.querySelector('dialog[open]') ||
        (event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable]'))
      )
        return
      event.preventDefault()
      open()
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [onOpen])

  function show(id: string) {
    const target = Array.from(document.querySelectorAll<HTMLElement>('[data-guide="' + id + '"]')).find(
      (node) => node.getClientRects().length,
    )
    if (!target) return setMissing(true)
    dialog.current?.close()
    target.scrollIntoView({ block: 'center', inline: 'nearest' })
    target.focus({ preventScroll: true })
    const highlight = { outline: '3px solid currentColor', outlineOffset: '4px' }
    target.animate([highlight, highlight, { ...highlight, outlineColor: 'transparent' }], {
      duration: 2200,
      easing: 'ease-in',
    })
  }

  return (
    <>
      <Button
        variant="outline"
        size={screen === 'menu' ? 'sm' : 'icon'}
        aria-label="Help"
        aria-haspopup="dialog"
        aria-keyshortcuts="?"
        title="Help (?)"
        onClick={open}
      >
        <CircleHelp size={16} aria-hidden />
        {screen === 'menu' && <span className="ml-1.5">Help</span>}
      </Button>
      <dialog
        ref={dialog}
        aria-labelledby="help-title"
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault()
            event.currentTarget.close()
          }
        }}
        onClose={() => {
          setMissing(false)
          setQuery('')
        }}
        className="m-auto w-[min(94vw,34rem)] max-h-[85dvh] overflow-auto rounded-2xl border border-border bg-card text-left text-sm font-normal text-foreground shadow-xl backdrop:bg-black/50"
      >
        <div className="sticky top-0 border-b border-border bg-card p-5">
          <div className="mb-3 flex items-center justify-between">
            <h2 id="help-title" className="text-lg font-semibold">
              {screen === 'menu' ? 'Warehouse help' : '3D replay help'}
            </h2>
            <Button variant="ghost" size="icon" aria-label="Close help" onClick={() => dialog.current?.close()}>
              <X size={18} />
            </Button>
          </div>
          <p className="mb-3 text-xs text-muted-foreground">
            Follow a guide here or copy its instructions into your own agent.
          </p>
          <input
            type="search"
            aria-label="Search guides"
            placeholder="Search guides"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              setMissing(false)
            }}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm"
          />
          {missing && <p role="status">This control is unavailable in the current view.</p>}
        </div>
        <div className="px-5">
          {topics.map((topic) => (
            <details key={topic.target} name="help-topic" className="border-b border-border py-4">
              <summary className="cursor-pointer font-medium">{topic.title}</summary>
              <ol className="my-4 list-decimal space-y-2 pl-5 leading-relaxed">
                {topic.steps.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
              <p className="mb-3 text-xs leading-relaxed text-muted-foreground">{topic.verify}</p>
              <Button size="sm" variant="outline" onClick={() => show(topic.control ?? topic.target)}>
                Show me · {topic.label}
              </Button>
              <AgentAction screen={screen} mode={mode} topic={topic} />
            </details>
          ))}
          {!topics.length && (
            <p role="status" className="py-4">
              No matching guides. Try a shorter search or clear the field.
            </p>
          )}
          <p className="py-4 text-xs text-muted-foreground">
            Press ? for help or Esc to close.{screen === 'viewer' && ' Playback is paused.'}
          </p>
        </div>
      </dialog>
    </>
  )
}
