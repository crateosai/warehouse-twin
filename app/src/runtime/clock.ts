/**
 * The sim clock.
 *
 * Owns time `t`. Each tick advances by wall-delta x speed; paused holds; seek jumps.
 * Framework-agnostic on purpose — the store drives it from an animation frame, the
 * tests drive it by hand.
 */

import type { Speed } from '../config/facility'

export interface ClockState {
  t: number
  playing: boolean
  speed: Speed
  windowStart: number
  windowEnd: number
}

export interface ClockTick {
  t: number
  /** True when the clock reached the end of the window and stopped. */
  ended: boolean
}

export class SimClock {
  private state: ClockState

  constructor(init: { windowStart: number; windowEnd: number; t?: number; speed?: Speed }) {
    this.state = {
      t: init.t ?? init.windowStart,
      playing: false,
      speed: init.speed ?? 6,
      windowStart: init.windowStart,
      windowEnd: init.windowEnd,
    }
  }

  get t(): number {
    return this.state.t
  }

  get playing(): boolean {
    return this.state.playing
  }

  get speed(): Speed {
    return this.state.speed
  }

  get window(): { start: number; end: number } {
    return { start: this.state.windowStart, end: this.state.windowEnd }
  }

  /** Progress through the window in [0,1] — what the scrubber renders. */
  get progress(): number {
    const span = this.state.windowEnd - this.state.windowStart
    if (span <= 0) return 0
    return (this.state.t - this.state.windowStart) / span
  }

  play(): void {
    // Restarting from the end replays the window rather than sitting stuck.
    if (this.state.t >= this.state.windowEnd) {
      this.state.t = this.state.windowStart
    }
    this.state.playing = true
  }

  pause(): void {
    this.state.playing = false
  }

  toggle(): void {
    if (this.state.playing) this.pause()
    else this.play()
  }

  setSpeed(speed: Speed): void {
    this.state.speed = speed
  }

  seek(t: number): void {
    this.state.t = clampTo(t, this.state.windowStart, this.state.windowEnd)
  }

  /** Seek by normalized window progress — what the scrubber drag produces. */
  seekProgress(u: number): void {
    const span = this.state.windowEnd - this.state.windowStart
    this.seek(this.state.windowStart + clampTo(u, 0, 1) * span)
  }

  setWindow(start: number, end: number): void {
    this.state.windowStart = start
    this.state.windowEnd = end
    this.state.t = clampTo(this.state.t, start, end)
  }

  /** Advance by a wall-clock delta in ms. Returns the new sim time. */
  tick(wallDeltaMs: number): ClockTick {
    if (!this.state.playing) return { t: this.state.t, ended: false }

    const next = this.state.t + wallDeltaMs * this.state.speed
    if (next >= this.state.windowEnd) {
      this.state.t = this.state.windowEnd
      this.state.playing = false
      return { t: this.state.t, ended: true }
    }

    this.state.t = next
    return { t: this.state.t, ended: false }
  }

  snapshot(): ClockState {
    return { ...this.state }
  }
}

function clampTo(value: number, min: number, max: number): number {
  return value < min ? min : value > max ? max : value
}

/** Replay clock in UTC. */
export function formatSiteTime(t: number): string {
  const date = new Date(t)
  const hh = String(date.getUTCHours()).padStart(2, '0')
  const mm = String(date.getUTCMinutes()).padStart(2, '0')
  const ss = String(date.getUTCSeconds()).padStart(2, '0')
  return `${hh}:${mm}:${ss}`
}

/** Short label for scrubber ticks. */
export function formatClockLabel(t: number): string {
  const date = new Date(t)
  const hh = String(date.getUTCHours()).padStart(2, '0')
  const mm = String(date.getUTCMinutes()).padStart(2, '0')
  return `${hh}:${mm}`
}

export function formatElapsed(ms: number): string {
  if (ms < 60_000) return Number((ms / 1000).toFixed(3)) + ' s'
  const seconds = Math.floor(ms / 1000)
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(n => String(n).padStart(2, '0')).join(':')
}
