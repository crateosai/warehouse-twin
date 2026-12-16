/**
 * The sim clock — playback semantics the whole UI hangs off.
 *
 * Pure time logic, driven by hand the way the store drives it from animation frames.
 */

import { describe, expect, it } from 'vitest'

import {
  formatClockLabel,
  formatSiteTime,
  SimClock,
} from '../app/src/runtime/clock'

const START = 1_000_000
const END = START + 100_000

function clock() {
  return new SimClock({ windowStart: START, windowEnd: END })
}

describe('SimClock', () => {
  it('starts paused at the window start', () => {
    const c = clock()
    expect(c.t).toBe(START)
    expect(c.playing).toBe(false)
    expect(c.progress).toBe(0)
  })

  it('does not advance while paused', () => {
    const c = clock()
    expect(c.tick(1_000)).toEqual({ t: START, ended: false })
  })

  it('advances by wall delta times speed', () => {
    const c = clock()
    c.play()
    c.setSpeed(6)
    expect(c.tick(1_000).t).toBe(START + 6_000)
  })

  it('stops exactly at the window end and reports it once', () => {
    const c = clock()
    c.play()
    c.setSpeed(240)
    const tick = c.tick(10_000_000)
    expect(tick).toEqual({ t: END, ended: true })
    expect(c.playing).toBe(false)
  })

  it('replays from the start when played again at the end', () => {
    const c = clock()
    c.seek(END)
    c.play()
    expect(c.t).toBe(START)
    expect(c.playing).toBe(true)
  })

  it('seek clamps into the window; seekProgress maps [0,1] onto it', () => {
    const c = clock()
    c.seek(END + 50_000)
    expect(c.t).toBe(END)
    c.seekProgress(0.5)
    expect(c.t).toBe(START + 50_000)
    c.seekProgress(-1)
    expect(c.t).toBe(START)
  })

  it('setWindow re-clamps the current time', () => {
    const c = clock()
    c.seek(START + 80_000)
    c.setWindow(START, START + 50_000)
    expect(c.t).toBe(START + 50_000)
  })

  it('toggle flips play state; snapshot is a copy', () => {
    const c = clock()
    c.toggle()
    expect(c.playing).toBe(true)
    const snap = c.snapshot()
    c.toggle()
    expect(snap.playing).toBe(true)
    expect(c.playing).toBe(false)
  })
})

describe('clock formatting', () => {
  it('renders the site clock in the dataset timeline', () => {
    const nineFifteen = Date.UTC(2026, 5, 15, 9, 15, 42)
    expect(formatSiteTime(nineFifteen)).toBe('09:15:42')
    expect(formatClockLabel(nineFifteen)).toBe('09:15')
  })
})
