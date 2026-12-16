/**
 * A planned wait, walked as the plan says.
 *
 * The timeline is the one place the replay is told something other than "uniform along the
 * arc", so each thing it changes is pinned: where the actor is mid-wait, which way it faces
 * while waiting, that a move without one is untouched, and that a malformed one is refused
 * at load rather than drawn.
 */

import { describe, expect, it } from 'vitest'

import { checkTimeline } from '../app/src/runtime/load'
import { headingAt, positionAt } from '../app/src/runtime/motion'
import type { MoveSegment, Vec3 } from '../app/src/contracts/replay'

// 10 m north, wait 5 s at the corner, 10 m east. Each leg takes 5 s: 15 s in all.
const path: Vec3[] = [[0, 0, 0], [0, 0, 10], [0, 0, 10], [10, 0, 10]]
const timeline = [0, 5000, 10000, 15000]
const waits: MoveSegment = { from: path[0], to: path[3], startTs: 1000, endTs: 16000, path, timeline }

describe('a move with a timeline', () => {
  it('stands still for the whole wait', () => {
    for (const t of [6000, 8500, 11000]) expect(positionAt(waits, t)).toEqual([0, 0, 10])
  })

  it('walks each leg at its own pace', () => {
    expect(positionAt(waits, 3500)).toEqual([0, 0, 5])
    expect(positionAt(waits, 13500)).toEqual([5, 0, 10])
  })

  it('keeps facing the way it came while it waits, then turns to leave', () => {
    expect(headingAt(waits, 8500)).toBeCloseTo(0)
    expect(headingAt(waits, 13500)).toBeCloseTo(Math.PI / 2)
  })

  it('is exact at every vertex, and clamps outside the move', () => {
    timeline.forEach((ms, i) => expect(positionAt(waits, 1000 + ms)).toEqual(path[i]))
    expect(positionAt(waits, 0)).toEqual(path[0])
    expect(positionAt(waits, 99_000)).toEqual(path[3])
  })

  it('leaves a move without one walking uniformly, as before', () => {
    const uniform: MoveSegment = { ...waits, timeline: undefined }
    // 20 m over 15 s: at 7.5 s it is 10 m along, at the corner — not waiting there.
    expect(positionAt(uniform, 8500)).toEqual([0, 0, 10])
    expect(positionAt(uniform, 12250)[0]).toBeCloseTo(5)
  })
})

describe('checkTimeline', () => {
  it('accepts a well-formed timeline and no timeline at all', () => {
    expect(checkTimeline(timeline, path, 15000)).toBeUndefined()
    expect(checkTimeline(undefined, path, 15000)).toBeUndefined()
  })

  it.each([
    ['a length that does not match the path', [0, 15000], /entries/],
    ['a start other than 0', [5, 5000, 10000, 15000], /start at 0/],
    ['time going back', [0, 6000, 5000, 15000], /goes back/],
    ['an end other than durMs', [0, 5000, 10000, 14000], /not durMs/],
    ['fractional milliseconds', [0, 5000.5, 10000, 15000], /whole/],
  ])('refuses %s', (_, bad, message) => {
    expect(checkTimeline(bad, path, 15000)).toMatch(message)
  })
})
