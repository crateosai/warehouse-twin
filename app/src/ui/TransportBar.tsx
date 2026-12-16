/**
 * Transport — play/pause, speed presets, scrubber and the running site clock.
 *
 * The scrubber writes straight through to the engine rather than into React state: a
 * drag is a seek, and the engine is the clock's owner. React only mirrors the result.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { Pause, Play, SkipBack } from 'lucide-react'

import { SPEEDS, type Speed } from '../config/facility'
import { formatClockLabel, formatSiteTime } from '../runtime/clock'
import { Button } from '@/ui/primitives'
import { engine, useTwinStore } from '../store'

interface WaveMarker {
  id: string
  ts: number
}

interface TransportBarProps {
  windowStart: number
  windowEnd: number
  focusStart: number
  focusEnd: number
  waveMarkers: WaveMarker[]
  focusEnabled?: boolean
  focusLabel?: string
}

export function TransportBar({
  windowStart,
  windowEnd,
  focusStart,
  focusEnd,
  waveMarkers,
  focusEnabled = true,
  focusLabel = 'surge window',
}: TransportBarProps) {
  const ui = useTwinStore((s) => s.ui)
  const trackRef = useRef<HTMLDivElement | null>(null)
  const [dragging, setDragging] = useState(false)

  const span = Math.max(1, windowEnd - windowStart)
  const t = ui?.t ?? windowStart
  const tick = span < 2000 ? (time: number) => new Date(time).toISOString().slice(11, 23)
    : span < 600_000 ? formatSiteTime : formatClockLabel
  const progress = Math.min(1, Math.max(0, (t - windowStart) / span))

  const seekFromClientX = useCallback(
    (clientX: number) => {
      const track = trackRef.current
      if (!track) return
      const rect = track.getBoundingClientRect()
      const u = (clientX - rect.left) / rect.width
      engine.seekProgress(u)
    },
    [],
  )

  useEffect(() => {
    if (!dragging) return
    const onMove = (event: PointerEvent) => seekFromClientX(event.clientX)
    const onUp = () => setDragging(false)
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
  }, [dragging, seekFromClientX])

  // Space toggles playback, the way every media scrubber does.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (event.defaultPrevented || target?.closest('dialog, input, textarea, select, button, a, [role="button"], [contenteditable]')) return
      if (event.code === 'Space') {
        event.preventDefault()
        engine.toggle()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const focusLeft = ((focusStart - windowStart) / span) * 100
  const focusWidth = ((focusEnd - focusStart) / span) * 100

  return (
    <div className="pointer-events-auto w-full rounded-lg border border-border bg-card p-3 shadow-lg">
      <div className="flex items-center gap-3">
        <Button
          variant="default"
          size="icon"
          onClick={() => engine.toggle()}
          data-guide="playback" aria-label={ui?.playing ? 'Pause' : 'Play'}
        >
          {ui?.playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
        </Button>
        {focusEnabled && (
          <Button
            variant="outline"
            size="icon"
            onClick={() => engine.seek(focusStart)}
            aria-label={`Jump to ${focusLabel}`}
          >
            <SkipBack className="h-4 w-4" />
          </Button>
        )}

        <div className="font-mono text-lg tabular-nums text-foreground">{formatSiteTime(t)} <small className="text-xs">UTC</small></div>

        {/* Wraps under the clock on narrow screens instead of clipping at the viewport
            edge — four min-width buttons plus the clock outgrow a phone. md+ forbids the
            wrap: a two-row bar there rises into the side columns, which clear a
            single-row bar only, and the columns are hidden below md anyway. */}
        <div className="ml-auto flex flex-wrap items-center justify-end gap-1 md:flex-nowrap">
          {SPEEDS.map((speed: Speed) => (
            <Button
              key={speed}
              variant={ui?.speed === speed ? 'default' : 'outline'}
              size="sm"
              className="min-w-[3.25rem] font-mono text-xs"
              onClick={() => engine.setSpeed(speed)}
              aria-pressed={ui?.speed === speed}
            >
              {speed}&times;
            </Button>
          ))}
        </div>
      </div>

      <div
        ref={trackRef}
        role="slider"
        tabIndex={0}
        aria-label="Replay position"
        aria-valuemin={windowStart}
        aria-valuemax={windowEnd}
        aria-valuenow={Math.round(t)}
        aria-valuetext={formatSiteTime(t)}
        className="relative mt-3 h-9 cursor-pointer select-none"
        onPointerDown={(event) => {
          setDragging(true)
          seekFromClientX(event.clientX)
        }}
        onKeyDown={(event) => {
          const stepMs = event.shiftKey ? 30 * 60_000 : 5 * 60_000
          if (event.key === 'ArrowLeft') {
            event.preventDefault()
            engine.seek(t - stepMs)
          } else if (event.key === 'ArrowRight') {
            event.preventDefault()
            engine.seek(t + stepMs)
          }
        }}
      >
        {/* Track */}
        <div className="absolute left-0 right-0 top-3 h-2 rounded-full bg-muted" />

        {/* The generated day runs wall to wall; the surge window is the part worth watching. */}
        {focusEnabled && (
          <div
            className="absolute top-3 h-2 rounded-full bg-accent"
            style={{ left: `${focusLeft}%`, width: `${focusWidth}%` }}
          />
        )}

        {/* Elapsed */}
        <div
          className="absolute left-0 top-3 h-2 rounded-full bg-primary"
          style={{ width: `${progress * 100}%` }}
        />

        {/* Wave releases — the beats a viewer wants to scrub between. */}
        {waveMarkers.map((marker) => {
          const left = ((marker.ts - windowStart) / span) * 100
          if (left < 0 || left > 100) return null
          return (
            <div
              key={marker.id}
              title={`${marker.id} released ${formatClockLabel(marker.ts)}`}
              className="absolute top-1 h-6 w-px bg-border"
              style={{ left: `${left}%` }}
            />
          )
        })}

        {/* Playhead */}
        <div
          className="absolute top-1.5 h-5 w-1 -translate-x-1/2 rounded-full bg-primary ring-2 ring-background"
          style={{ left: `${progress * 100}%` }}
        />

        {/* Time axis */}
        <div className="absolute inset-x-0 bottom-0 flex justify-between font-mono text-[10px] text-muted-foreground">
          <span>{tick(windowStart)}</span>
          <span>{tick(windowStart + span / 2)}</span>
          <span>{tick(windowEnd)}</span>
        </div>
      </div>
    </div>
  )
}
