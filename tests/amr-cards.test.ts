import { beforeAll, describe, expect, it } from 'vitest'
import { join } from 'node:path'
import { loadDataset, type LoadedDataset } from '../app/src/runtime/load'
import { worldStateAt } from '../app/src/runtime/playhead'
import type { TwinEvent } from '../app/src/contracts/replay'
import { FileBundleSource } from './fixture'
import { lastWorked, stillFor } from '../app/src/ui/standing'

// The robot study's day, built by `npm run scenarios`.
const STUDY = join(import.meta.dirname, '..', 'app', 'public', 'dataset', 'amr')

let dataset: LoadedDataset

describe('the robot zone cards read the log', () => {
  beforeAll(async () => {
    dataset = await loadDataset(new FileBundleSource(STUDY))
  }, 180_000)

  const times = () => {
    const { windowStart, windowEnd } = dataset.meta
    return [0.25, 0.4, 0.55, 0.7].map((f) => Math.round(windowStart + (windowEnd - windowStart) * f))
  }

  it("a robot's card says its mission, the cartons aboard and the lines picked into them", () => {
    let checked = 0
    for (const t of times()) {
      const world = worldStateAt(dataset, t)
      const upTo = dataset.events.filter((e: TwinEvent) => e.ts <= t)
      for (const actor of Object.values(world.actors)) {
        if (actor.kind !== 'AMR' || !actor.meta?.mission) continue
        const induct = upTo.filter((e) => e.type === 'AMR_INDUCT' && e.payload?.robot === actor.id).at(-1)
        expect(induct?.refs.taskId).toBe(actor.meta.mission)
        const aboard = (induct?.payload?.cartons as { lpn: string }[]).map((c) => c.lpn)
        expect((actor.meta.cartons as { lpn: string }[]).map((c) => c.lpn)).toEqual(aboard)
        const picks = upTo.filter((e) => e.type === 'PICK_CONFIRM' && e.payload?.robot === actor.id && e.ts >= induct!.ts)
        expect(actor.meta.missionLines).toBe(picks.length)
        expect(actor.meta.missionUnits).toBe(picks.reduce((sum, e) => sum + Number(e.payload?.qty ?? 0), 0))
        checked += 1
      }
    }
    expect(checked).toBeGreaterThan(20)
  })

  it('a carton set down rests at the height it was set down at: on its layer, or on the rollers', () => {
    // A finished move used to take its height from the named location, so a pallet's
    // cartons all dropped to the deck when they landed and the layers collapsed into one,
    // and a carton waiting on a sort lane sat on the floor under the rollers.
    let onLayers = 0
    let onRollers = 0
    for (const t of times()) {
      const world = worldStateAt(dataset, t)
      const last = new Map<string, TwinEvent>()
      for (const e of dataset.events) {
        if (e.ts > t) break
        if ((e.type === 'PALLETIZE' || e.type === 'CONVEY') && e.payload?.kind === 'CARTON' && e.actorId) last.set(e.actorId, e)
      }
      for (const [id, e] of last) {
        const actor = world.actors[id]
        if (!actor?.visible || actor.carriedBy || e.ts + (e.durMs ?? 0) >= t) continue
        const path = e.payload?.path as [number, number, number][]
        const tail = path[path.length - 1]
        expect(actor.pos[1], `${id} after ${e.id} (${e.type})`).toBeCloseTo(tail[1], 3)
        // Above the bottom layer, which stands on the deck 0.125 m up.
        if (e.type === 'PALLETIZE' && tail[1] > 0.3) onLayers += 1
        if (e.type === 'CONVEY') onRollers += 1
      }
    }
    // A pallet of this day's cartons, each an order's lines, closes on cube at about ten, so
    // few stand in a second layer at any one moment: 14 over the four moments.
    expect(onLayers).toBeGreaterThan(5)
    expect(onRollers).toBeGreaterThan(0)
  })

  it('a palletizer who set a carton down in the last two minutes is working, not waiting', () => {
    let checked = 0
    for (const t of times()) {
      const world = worldStateAt(dataset, t)
      for (const actor of Object.values(world.actors)) {
        if (!actor.id.startsWith('PZ-')) continue
        const placed = dataset.events.filter(
          (e: TwinEvent) => e.type === 'PALLETIZE' && e.payload?.by === actor.id && e.ts <= t,
        ).at(-1)
        if (!placed || t - (placed.ts + (placed.durMs ?? 0)) >= 110_000) continue
        expect(stillFor(lastWorked(actor.move?.endTs, actor.meta?.handledUntil), t), `${actor.id} at ${t}`).toBeUndefined()
        checked += 1
      }
    }
    expect(checked).toBeGreaterThan(3)
  })

  it('a shipper drives to a pallet stand empty and carries only the pallet it takes to staging', () => {
    // Midway through trips of each kind, spread across the day.
    const trips = dataset.events.filter(
      (e: TwinEvent) => e.type === 'PALLETIZE' && e.actorId?.startsWith('SH-') && (e.durMs ?? 0) > 2000,
    )
    const toStaging = (e: TwinEvent) => dataset.master.locations[e.toLoc ?? '']?.type === 'STAGE'
    const pick = (list: TwinEvent[]) => list.filter((_, i) => i % Math.max(1, Math.floor(list.length / 6)) === 0)
    const sample = [...pick(trips.filter(toStaging)), ...pick(trips.filter((e) => !toStaging(e)))]
    let empty = 0
    let loaded = 0
    for (const trip of sample) {
      const t = trip.ts + Math.floor((trip.durMs ?? 0) / 2)
      const actor = worldStateAt(dataset, t).actors[trip.actorId!]
      expect(Boolean(actor?.carrying), `${trip.actorId} on ${trip.id}`).toBe(toStaging(trip))
      if (toStaging(trip)) loaded += 1
      else empty += 1
    }
    expect(empty).toBeGreaterThan(3)
    expect(loaded).toBeGreaterThan(3)
  })

  it("a station associate's card counts the cartons they took off and put on", () => {
    let checked = 0
    for (const t of times()) {
      const world = worldStateAt(dataset, t)
      const upTo = dataset.events.filter((e: TwinEvent) => e.ts <= t)
      for (const actor of Object.values(world.actors)) {
        if (!actor.id.startsWith('IN-')) continue
        const count = (type: string) =>
          upTo
            .filter((e) => e.type === type && e.actorId === actor.id)
            .reduce((sum, e) => sum + ((e.payload?.cartons as unknown[]) ?? []).length, 0)
        expect(Number(actor.meta?.cartonsOff ?? 0)).toBe(count('AMR_DROPOFF'))
        expect(Number(actor.meta?.cartonsOn ?? 0)).toBe(count('AMR_INDUCT'))
        checked += 1
      }
    }
    expect(checked).toBeGreaterThan(8)
  })
})
