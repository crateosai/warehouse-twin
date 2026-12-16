/**
 * The fold is the core, so this is where the testing goes.
 *
 * Four properties, all asserted against the real seed-42 bundle:
 *
 *  1. **Purity** — same (state, events) always yields the same output, and the input is
 *     never mutated.
 *  2. **Dual-path equivalence** — the incremental playhead and the snapshot fold are two
 *     independent routes to a world state and must agree at any `t`. This is the check
 *     that catches drift in CI rather than on stage.
 *  3. **Closed-form interpolation** — position is a function of absolute `t`, so reaching
 *     a time by playing, scrubbing forward, or scrubbing backward is identical.
 *  4. **Conservation** — inventory never goes negative at any point in the replay.
 */

import { beforeAll, describe, expect, it } from 'vitest'

import {
  assertConservation,
  buildSnapshots,
  lastEventIndexAtOrBefore,
  loadDataset,
  snapshotIndexAt,
  validateDataset,
  type LoadedDataset,
} from '../app/src/runtime/load'
import {
  applyEvent,
  cloneWorldState,
  createReduceContext,
  fold,
  initialWorldState,
} from '../app/src/runtime/reduce'
import { Playhead, worldStateAt } from '../app/src/runtime/playhead'
import type { Actor, WorldState } from '../app/src/contracts/replay'
import { bundle, FileBundleSource, seededRandom } from './fixture'

let dataset: LoadedDataset

beforeAll(async () => {
  dataset = await loadDataset(new FileBundleSource())
}, 60_000)

/** Compare the parts of a world state that must match exactly across paths. */
function comparable(state: WorldState) {
  const actors = Object.keys(state.actors)
    .sort()
    .map((id) => {
      const actor = state.actors[id]
      return {
        id,
        kind: actor.kind,
        visible: actor.visible,
        // Both the fold's settled position and the interpolated view must match: the
        // first proves the fold agreed, the second proves interpolation is a pure
        // function of absolute t rather than of how we arrived at it.
        pos: actor.pos.map((v) => Math.round(v * 1000) / 1000),
        renderPos: actor.renderPos?.map((v) => Math.round(v * 1000) / 1000) ?? null,
        service: actor.service ?? null,
        carrying: actor.carrying ?? false,
      }
    })
  return {
    actors,
    doorOccupied: state.doorOccupied,
    laneCounts: state.laneCounts,
    waves: state.waves,
    totals: state.totals,
  }
}

describe('dataset', () => {
  it('loads and passes structural validation', async () => {
    const raw = await bundle()
    expect(validateDataset(raw)).toEqual([])
    expect(raw.events.length).toBeGreaterThan(1000)
  })

  it('is sorted by (ts, id) with no duplicate ids', async () => {
    const { events } = await bundle()
    const seen = new Set<string>()
    for (let i = 1; i < events.length; i += 1) {
      const prev = events[i - 1]
      const cur = events[i]
      expect(cur.ts).toBeGreaterThanOrEqual(prev.ts)
      if (cur.ts === prev.ts) expect(cur.id > prev.id).toBe(true)
      expect(seen.has(cur.id)).toBe(false)
      seen.add(cur.id)
    }
  })

  it('was generated from the layout this app draws', async () => {
    // loadDataset() throws LayoutMismatchError otherwise; reaching beforeAll proves it,
    // but assert explicitly so the reason is named when it fails.
    const { meta } = await bundle()
    expect(meta.layoutHash).toMatch(/^content-v1:[0-9a-f]{8}$/)
  })
})

describe('fold purity', () => {
  it('does not mutate the state it is given', async () => {
    const raw = await bundle()
    const ctx = createReduceContext(raw.master)
    const start = initialWorldState(raw.master, raw.meta.windowStart)
    const before = JSON.stringify(comparable(start))

    fold(start, raw.events.slice(0, 500), ctx)

    expect(JSON.stringify(comparable(start))).toEqual(before)
  })

  it('is deterministic for the same inputs', async () => {
    const raw = await bundle()
    const ctx = createReduceContext(raw.master)
    const start = initialWorldState(raw.master, raw.meta.windowStart)
    const slice = raw.events.slice(0, 2000)

    const a = fold(cloneWorldState(start), slice, ctx)
    const b = fold(cloneWorldState(start), slice, ctx)

    expect(comparable(a)).toEqual(comparable(b))
  })

  it('applies one event identically however the draft was produced', async () => {
    const raw = await bundle()
    const ctx = createReduceContext(raw.master)
    const base = fold(initialWorldState(raw.master, raw.meta.windowStart), raw.events.slice(0, 800), ctx)

    const viaFold = fold(base, [raw.events[800]], ctx)
    const viaApply = cloneWorldState(base)
    applyEvent(viaApply, raw.events[800], ctx)

    expect(comparable(viaApply)).toEqual(comparable(viaFold))
  })
})

describe('dual-path equivalence', () => {
  it('incremental playhead agrees with snapshot fold at random times', async () => {
    const random = seededRandom(20260727)
    const { windowStart, windowEnd } = dataset.meta
    const span = windowEnd - windowStart

    // Ascending times so the playhead genuinely takes its incremental path; a shuffled
    // order would make it rebuild every step and prove nothing.
    const times = Array.from({ length: 120 }, () => windowStart + Math.floor(random() * span)).sort(
      (a, b) => a - b,
    )

    const playhead = new Playhead(dataset, windowStart)
    for (const t of times) {
      const incremental = playhead.seek(t)
      const rebuilt = worldStateAt(dataset, t)
      expect(comparable(incremental)).toEqual(comparable(rebuilt))
    }
  })

  it('reaches the same state going backward as forward', async () => {
    const { windowStart, windowEnd } = dataset.meta
    const mid = windowStart + Math.floor((windowEnd - windowStart) * 0.55)

    const forward = new Playhead(dataset, windowStart)
    forward.seek(mid)

    const backward = new Playhead(dataset, windowStart)
    backward.seek(windowEnd)
    backward.seek(mid)

    expect(comparable(forward.world)).toEqual(comparable(backward.world))
  })

  it('is unaffected by how many steps were taken to get there', async () => {
    const { windowStart, windowEnd } = dataset.meta
    const target = windowStart + Math.floor((windowEnd - windowStart) * 0.4)

    const oneStep = new Playhead(dataset, windowStart)
    oneStep.seek(target)

    const manySteps = new Playhead(dataset, windowStart)
    for (let i = 1; i <= 40; i += 1) {
      manySteps.seek(windowStart + ((target - windowStart) * i) / 40)
    }

    expect(comparable(oneStep.world)).toEqual(comparable(manySteps.world))
  })
})

describe('snapshots and indexing', () => {
  it('binary searches agree with a linear scan', async () => {
    const raw = await bundle()
    const random = seededRandom(99)
    const span = raw.meta.windowEnd - raw.meta.windowStart

    for (let i = 0; i < 50; i += 1) {
      const t = raw.meta.windowStart + Math.floor(random() * span)

      let expected = -1
      for (let j = 0; j < raw.events.length; j += 1) {
        if (raw.events[j].ts <= t) expected = j
        else break
      }
      expect(lastEventIndexAtOrBefore(raw.events, t)).toBe(expected)

      const snapIndex = snapshotIndexAt(dataset.snapshots, t)
      expect(dataset.snapshots[snapIndex].ts).toBeLessThanOrEqual(t)
      if (snapIndex + 1 < dataset.snapshots.length) {
        expect(dataset.snapshots[snapIndex + 1].ts).toBeGreaterThan(t)
      }
    }
  })

  it('every snapshot equals a fold from the window start', async () => {
    const raw = await bundle()
    const ctx = createReduceContext(raw.master)
    const snapshots = buildSnapshots(raw, ctx)

    // Spot-check a few rather than all: each is an O(events) fold.
    for (const index of [1, Math.floor(snapshots.length / 2), snapshots.length - 1]) {
      const snap = snapshots[index]
      const rebuilt = fold(
        initialWorldState(raw.master, raw.meta.windowStart),
        raw.events.filter((e) => e.ts <= snap.ts),
        ctx,
        snap.ts,
      )
      expect(comparable(rebuilt)).toEqual(comparable(snap.state))
    }
  })
})

describe('conservation', () => {
  it('never drives a location negative across the whole window', async () => {
    expect(assertConservation(await bundle())).toEqual([])
  })

  it('reports the pick and inventory key when a location runs negative', async () => {
    const raw = await bundle()
    const pick = raw.events.find(event => event.type === 'PICK_CONFIRM' && event.fromLoc && event.refs.sku && event.payload?.qty)
    if (!pick) throw new Error('Fixture has no pick that consumes inventory')
    expect(assertConservation({ ...raw, events: [pick], master: { ...raw.master, inventory: {} } }))
      .toEqual([expect.stringContaining('Missing opening stock')])
  })

  it('every carton that is built later leaves, as itself or aboard its pallet', async () => {
    const { events } = await bundle()
    const built = new Set<string>()
    const shipped = new Set<string>()
    const aboard = new Map<string, string>()

    // Palletizing is an identity change, like a tote packed out into a carton: the carton
    // stops being a unit load in its own right and leaves inside the pallet it was built
    // onto. The chain has to follow that, or the invariant reports 1,162 orphans the
    // moment the sort lanes start building pallets — which is exactly what it did.
    for (const event of events) {
      const carton = event.payload?.cartonId ?? event.refs.lpn
      if (event.type === 'CARTONIZE' && carton) built.add(String(carton))
      if (event.type === 'SHIP_CONFIRM' && carton) shipped.add(String(carton))
      if (event.type === 'PALLETIZE' && Array.isArray(event.payload?.consumed)) {
        const pallet = event.refs.lpn
        if (pallet) {
          for (const id of event.payload.consumed as unknown[]) aboard.set(String(id), pallet)
        }
      }
    }

    expect(built.size).toBeGreaterThan(0)
    const left = (id: string) => shipped.has(id) || shipped.has(aboard.get(id) ?? '')
    expect([...built].filter((id) => !left(id))).toEqual([])
    // And palletizing must actually be happening — an empty map would make this vacuous.
    expect(aboard.size).toBeGreaterThan(1000)
  })
})

describe('no teleports', () => {
  it('actors never jump further than their move allows between frames', async () => {
    const { windowStart } = dataset.meta
    const start = windowStart + 3 * 3_600_000
    const stepMs = 1_000
    const playhead = new Playhead(dataset, start)

    // Carried freight is wherever its carrier is — same resolution the scene and the
    // fidelity harness use. Reading raw `pos` made a tote's hand-off look like a
    // teleport: its dormant pos is the first pick face, while on screen it rode the
    // picker to the last one.
    const resolvedPos = (actors: Record<string, Actor>, id: string): [number, number, number] => {
      let actor = actors[id]
      for (let depth = 0; depth < 4 && actor.carriedBy && actors[actor.carriedBy]; depth += 1) {
        actor = actors[actor.carriedBy]
      }
      return [...(actor.renderPos ?? actor.pos)] as [number, number, number]
    }

    let previous = new Map<string, [number, number, number]>()
    for (const id in playhead.world.actors) {
      previous.set(id, resolvedPos(playhead.world.actors, id))
    }

    const jumps: string[] = []
    for (let i = 1; i <= 400; i += 1) {
      const world = playhead.seek(start + i * stepMs)
      const next = new Map<string, [number, number, number]>()

      for (const id in world.actors) {
        const actor = world.actors[id]
        const pos = resolvedPos(world.actors, id)
        next.set(id, pos)

        const before = previous.get(id)
        // Only actors that were already present and are mid-move must move continuously;
        // an actor's first appearance is a spawn, not a jump.
        if (!before || !actor.move) continue
        const dx = pos[0] - before[0]
        const dz = pos[2] - before[2]
        const travelled = Math.hypot(dx, dz)

        // A move is bounded by its own span: the most it can cover in one step is its
        // whole length scaled by the fraction of the move the step represents.
        const span = Math.max(1, actor.move.endTs - actor.move.startTs)
        const moveLength = Math.hypot(
          actor.move.to[0] - actor.move.from[0],
          actor.move.to[2] - actor.move.from[2],
        )
        // Paths are longer than the straight line, so allow a generous factor; the point
        // is to catch teleports across the building, not to re-measure the route.
        const bound = (moveLength + 25) * (stepMs / span) * 6 + 1
        if (travelled > bound) {
          jumps.push(`${id} moved ${travelled.toFixed(1)}m in ${stepMs}ms (bound ${bound.toFixed(1)}m)`)
        }
      }
      previous = next
    }

    expect(jumps.slice(0, 5)).toEqual([])
  })
})
