import { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, Video } from 'lucide-react'
import type { camerasOf } from '../config/layout'
import { useTwinStore } from '../store'
import { Button } from './primitives'

export function CameraPicker({ presets }: { presets: ReturnType<typeof camerasOf> }) {
  const current = useTwinStore(state => state.cameraPreset)
  const focus = useTwinStore(state => state.focusCamera)
  const root = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const name = presets.find(preset => preset.id === current)?.label ?? 'Camera'

  useEffect(() => {
    if (!open) return
    function dismiss(event: PointerEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [open])

  function close() {
    setOpen(false)
    root.current?.querySelector('button')?.focus()
  }

  return (
    <div
      ref={root}
      className={presets.length > 6 ? 'relative 2xl:hidden' : 'relative xl:hidden'}
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
      }}
      onKeyDown={event => {
        if (open && event.key === 'Escape') {
          event.stopPropagation()
          close()
        }
      }}
    >
      <Button data-guide="camera" size="sm" variant="outline" aria-expanded={open} aria-label={'Camera view, ' + name}
        className="gap-1.5" onClick={() => setOpen(!open)}>
        <Video size={15} aria-hidden />
        <span className="hidden sm:inline">{name}</span>
        <ChevronDown size={14} aria-hidden />
      </Button>
      {open && (
        <div role="group" aria-label="Camera presets" className="absolute left-0 top-full z-20 mt-2 grid w-44 gap-1 rounded-xl border border-border bg-card p-1.5 shadow-xl">
          {presets.map(({id,label}) => (
            <button type="button" key={id} aria-pressed={current===id}
              className="flex items-center justify-between rounded-md px-3 py-2 text-left text-sm hover:bg-muted focus-visible:bg-muted aria-pressed:bg-muted aria-pressed:font-semibold"
              onClick={()=>{focus(id);close()}}>
              {label}
              {current===id && <Check size={15} aria-hidden />}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
