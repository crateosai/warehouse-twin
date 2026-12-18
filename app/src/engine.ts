/**
 * The replay engine — clock, playhead and the frame loop.
 *
 * Deliberately outside React. During playback the world state changes every frame; if
 * that lived in React state the whole overlay would re-render at 60 fps to move a few
 * boxes. So the engine drives two audiences at two rates:
 *
 *   • the scene subscribes per frame and reads `world()` imperatively;
 *   • the UI subscribes to a throttled snapshot (~6 Hz) of only the things it displays.
 *
 * Both read the same fold, so the overlay can never disagree with the animation.
 */

import type { Speed } from './config/facility'
import { SimClock } from './runtime/clock'
import { lastEventIndexAtOrBefore, loadDataset, type LoadedDataset } from './runtime/load'
import { Playhead } from './runtime/playhead'
import type { DatasetSource, WaveStat, WorldState } from './contracts/replay'
import type { EquipmentObservation, EquipmentState } from './contracts/equipment'

/** How often the HTML overlay is refreshed while playing. */
const UI_REFRESH_MS = 160
const EQUIPMENT_STATUS_LIMIT = 6

export type EngineStatus = 'idle' | 'loading' | 'ready' | 'error'

/** The slice of world state the overlay renders. Small on purpose — it is copied often. */
export interface UiSnapshot {
  t: number
  playing: boolean
  speed: Speed
  waves: WaveStat[]
  laneCounts: Record<string, number>
  totals: WorldState['totals']
  zoneProductivity: WorldState['zoneProductivity']
  equipment: { total: number; visible: readonly [string, EquipmentObservation][] }
  visibleActors: number
  visibleRobots: number
  lastPickLocation?: string
  lastPickStock?: string
}

export interface EngineListeners {
  onFrame?: (world: WorldState, t: number) => void
  onUi?: (snapshot: UiSnapshot) => void
  onStatus?: (status: EngineStatus, error?: string) => void
}

export function equipmentOverview(states: ReadonlyMap<string, EquipmentObservation>): UiSnapshot['equipment'] {
  const buckets: Record<EquipmentState, [string, EquipmentObservation][]> = { faulted: [], stopped: [], running: [] }
  for (const [id, observation] of states) {
    const bucket = buckets[observation.state]
    if (bucket.length < EQUIPMENT_STATUS_LIMIT) bucket.push([id, observation])
  }
  return { total: states.size, visible: [...buckets.faulted, ...buckets.stopped, ...buckets.running].slice(0, EQUIPMENT_STATUS_LIMIT) }
}

export class TwinEngine {
  private dataset?: LoadedDataset
  private clock?: SimClock
  private playhead?: Playhead

  private frameListeners = new Set<(world: WorldState, t: number) => void>()
  private uiListeners = new Set<(snapshot: UiSnapshot) => void>()
  private statusListeners = new Set<(status: EngineStatus, error?: string) => void>()

  private rafId = 0
  private lastFrameWallMs = 0
  private lastUiPushMs = 0
  private status: EngineStatus = 'idle'
  private loadGeneration = 0

  // -- lifecycle -----------------------------------------------------------------------

  async load(source: DatasetSource): Promise<LoadedDataset> {
    const generation = ++this.loadGeneration
    this.clock?.pause()
    this.stopLoop()
    this.setStatus('loading')
    try {
      const dataset = await loadDataset(source)
      if (generation !== this.loadGeneration) return dataset
      this.dataset = dataset
      // Synthetic scenarios are authored around their focus window. A bundle that carries
      // evidence-backed capabilities is an evidence exploration: opening at a late peak folds
      // and renders a large accumulated state before the first frame. Start it at the carried
      // window boundary and keep the activity focus as an explicit transport action.
      const initialT = dataset.meta.presentation
        ? dataset.meta.windowStart
        : dataset.meta.focusStart
      this.clock = new SimClock({
        // The scrubber spans the whole generated day; the camera opens on the surge
        // window, which is where the story is.
        windowStart: dataset.meta.windowStart,
        windowEnd: dataset.meta.windowEnd,
        t: initialT,
        speed: 6,
      })
      this.playhead = new Playhead(dataset, initialT)
      this.setStatus('ready')
      this.pushFrame()
      this.pushUi(true)
      return dataset
    } catch (error) {
      if (generation === this.loadGeneration) {
        this.setStatus('error', error instanceof Error ? error.message : String(error))
      }
      throw error
    }
  }

  dispose(): void {
    this.loadGeneration += 1
    this.stopLoop()
    this.frameListeners.clear()
    this.uiListeners.clear()
    this.statusListeners.clear()
  }

  // -- subscriptions -------------------------------------------------------------------

  subscribe(listeners: EngineListeners): () => void {
    const { onFrame, onUi, onStatus } = listeners
    if (onFrame) this.frameListeners.add(onFrame)
    if (onUi) this.uiListeners.add(onUi)
    if (onStatus) this.statusListeners.add(onStatus)
    return () => {
      if (onFrame) this.frameListeners.delete(onFrame)
      if (onUi) this.uiListeners.delete(onUi)
      if (onStatus) this.statusListeners.delete(onStatus)
    }
  }

  // -- reads ---------------------------------------------------------------------------

  get ready(): boolean {
    return this.status === 'ready' && this.playhead !== undefined
  }

  get data(): LoadedDataset | undefined {
    return this.dataset
  }

  get t(): number {
    return this.clock?.t ?? 0
  }

  get playing(): boolean {
    return this.clock?.playing ?? false
  }

  get speed(): Speed {
    return this.clock?.speed ?? 6
  }

  /** The current world state. Read-only by contract; the scene must not mutate it. */
  world(): WorldState | undefined {
    return this.playhead?.world
  }

  // -- transport -----------------------------------------------------------------------

  play(): void {
    if (!this.clock) return
    this.clock.play()
    this.startLoop()
    this.pushUi(true)
  }

  pause(): void {
    if (!this.clock) return
    this.clock.pause()
    this.stopLoop()
    this.pushUi(true)
  }

  toggle(): void {
    if (this.playing) this.pause()
    else this.play()
  }

  setSpeed(speed: Speed): void {
    this.clock?.setSpeed(speed)
    this.pushUi(true)
  }

  /** Jump to an absolute sim time. Rebuilds from the nearest snapshot when moving back. */
  seek(t: number): void {
    if (!this.clock || !this.playhead) return
    this.clock.seek(t)
    this.playhead.seek(this.clock.t)
    this.pushFrame()
    this.pushUi(true)
  }

  seekProgress(u: number): void {
    if (!this.clock) return
    this.clock.seekProgress(u)
    this.seek(this.clock.t)
  }

  get progress(): number {
    return this.clock?.progress ?? 0
  }

  // -- loop ----------------------------------------------------------------------------

  private startLoop(): void {
    if (this.rafId) return
    this.lastFrameWallMs = performance.now()
    const step = (now: number) => {
      this.rafId = requestAnimationFrame(step)
      // Clamp the wall delta so a backgrounded tab does not resume with a huge jump.
      const wallDelta = Math.min(now - this.lastFrameWallMs, 250)
      this.lastFrameWallMs = now

      const clock = this.clock
      const playhead = this.playhead
      if (!clock || !playhead) return

      const tick = clock.tick(wallDelta)
      playhead.seek(tick.t)
      this.pushFrame()
      this.pushUi(false, now)

      if (tick.ended) {
        this.stopLoop()
        this.pushUi(true)
      }
    }
    this.rafId = requestAnimationFrame(step)
  }

  private stopLoop(): void {
    if (!this.rafId) return
    cancelAnimationFrame(this.rafId)
    this.rafId = 0
  }

  // -- notification --------------------------------------------------------------------

  private pushFrame(): void {
    const world = this.playhead?.world
    if (!world) return
    for (const listener of this.frameListeners) listener(world, world.t)
  }

  private pushUi(force: boolean, now = performance.now()): void {
    if (!force && now - this.lastUiPushMs < UI_REFRESH_MS) return
    this.lastUiPushMs = now
    const snapshot = this.uiSnapshot()
    if (!snapshot) return
    for (const listener of this.uiListeners) listener(snapshot)
  }

  private uiSnapshot(): UiSnapshot | undefined {
    const world = this.playhead?.world
    const clock = this.clock
    if (!world || !clock) return undefined

    let visible = 0
    let visibleRobots = 0
    for (const id in world.actors) {
      const actor = world.actors[id]
      if (!actor.visible) continue
      visible += 1
      if (actor.kind === 'AMR') visibleRobots += 1
    }

    const picks = this.dataset?.pickMarkers ?? []
    const pick = picks[lastEventIndexAtOrBefore(picks, clock.t)]
    const stock = pick?.stockKey ? world.inventory[pick.stockKey] : undefined
    const meta = this.dataset?.meta
    const showBalance = meta?.source?.adapter === 'csv' || meta?.presentation?.features.physicalMotion.supported === false

    return {
      t: clock.t,
      playing: clock.playing,
      speed: clock.speed,
      waves: Object.values(world.waves).sort((a, b) => a.releasedAt - b.releasedAt),
      laneCounts: { ...world.laneCounts },
      totals: { ...world.totals },
      zoneProductivity: world.zoneProductivity,
      equipment: equipmentOverview(world.equipmentStates),
      visibleActors: visible,
      visibleRobots,
      lastPickLocation: pick?.location,
      lastPickStock: stock !== undefined && showBalance
        ? pick.sku + ' · ' + stock + ' in replay' : undefined,
    }
  }

  private setStatus(status: EngineStatus, error?: string): void {
    this.status = status
    for (const listener of this.statusListeners) listener(status, error)
  }
}
