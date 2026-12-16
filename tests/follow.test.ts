/**
 * The follow card's one derived value: is this person working, or standing still?
 *
 * It matters because the card had no answer. It showed `meta.activity` — the last thing
 * the reducers saw someone do — and kept showing it, so a picker motionless for fifteen
 * minutes waiting on a replenishment read exactly like one mid-pick. Someone following
 * that picker reasonably concluded the replay was broken.
 *
 * Tested here rather than through the card, because the card's render path is a branch on
 * this value and this is the part that can be wrong by a factor of sixty.
 */

import { describe, expect, it } from 'vitest'

import { lastWorked, stillFor } from '../app/src/ui/standing'

const MIN = 60_000

describe('standing still', () => {
  it('says nothing while someone is working', () => {
    // A pick is 20-45 s and a pack under two minutes. Being stationary through one is
    // doing the job, not waiting, and a card that called it waiting would cry wolf on
    // every stop the picker made.
    expect(stillFor(0, 0)).toBeUndefined()
    expect(stillFor(0, 45_000)).toBeUndefined()
    expect(stillFor(0, 119_000)).toBeUndefined()
  })

  it('reports a genuine wait, in whole minutes', () => {
    expect(stillFor(0, 2 * MIN)).toBe(2 * MIN)
    // The 15-minute stall that prompted this: PK-02 stood at A01E04 from 12:45:56 waiting
    // for RP-01 to restock A10E06 at 13:02:07.
    expect(stillFor(0, 15 * MIN + 25_000)).toBe(15 * MIN)
    expect(stillFor(0, 47 * MIN)).toBe(47 * MIN)
  })

  it('rounds down to the displayed minute, so the card is not re-rendered every frame', () => {
    // The card re-renders on a change of signature. An un-rounded millisecond count
    // changes every frame, which would put a 240x replay back on React's render path —
    // the exact cost the whole follow implementation is built to avoid.
    const a = stillFor(0, 5 * MIN + 1)
    const b = stillFor(0, 5 * MIN + 59_000)
    expect(a).toBe(b)
  })

  it('has nothing to say about an actor that has never moved', () => {
    // No move on the actor at all is not the same as a move that ended a while ago, and
    // conflating them made an equivalent check vacuous elsewhere in this codebase.
    expect(stillFor(undefined, 10 * MIN)).toBeUndefined()
  })
})

describe('working where you stand', () => {
  it('counts handling as work, so a palletizer building a pallet is not waiting', () => {
    // PZ-01 walked to lane 2 at 10:30:20 and built there for minutes on end; read from their
    // last walk alone, the card said "Waiting · 2 min" while they set a pallet's last carton.
    const walked = 0
    const placed = 3 * MIN
    expect(stillFor(lastWorked(walked, placed), placed + 30_000)).toBeUndefined()
    expect(stillFor(lastWorked(walked, placed), placed + 2 * MIN)).toBe(2 * MIN)
  })

  it('takes the later of the last walk and the last handling', () => {
    expect(lastWorked(5 * MIN, 2 * MIN)).toBe(5 * MIN)
    expect(lastWorked(undefined, 2 * MIN)).toBe(2 * MIN)
    expect(lastWorked(5 * MIN, undefined)).toBe(5 * MIN)
    expect(lastWorked(undefined, undefined)).toBeUndefined()
  })
})
