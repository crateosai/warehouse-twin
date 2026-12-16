/**
 * The playhead — two ways to reach a world state, guaranteed to agree.
 *
 * Forward play advances a cursor and applies only the events that just passed:
 * O(events since last frame). Seeking, reversing or jumping rebuilds from the
 * nearest snapshot. Both routes call the same `applyEvent`, and a test asserts they
 * land on identical state at random t across the window.
 */

import { poseHandoffs } from './carton-transfer'
import { lastEventIndexAtOrBefore, snapshotIndexAt } from './load'
import type { LoadedDataset } from './load'
import { applyEvent, cloneWorldState, interpolate } from './reduce'
import type { WorldState } from '../contracts/replay'

/**
 * Rebuild state at `t` from the nearest snapshot. Pure with respect to the dataset:
 * calling it twice with the same `t` yields equal states.
 */
export function worldStateAt(dataset: LoadedDataset, t: number): WorldState {
  const snapIndex = snapshotIndexAt(dataset.snapshots, t)
  const snap = dataset.snapshots[snapIndex]

  const state = cloneWorldState(snap.state)
  const events = dataset.events

  let cursor = snap.cursor
  while (cursor < events.length && events[cursor].ts <= t) {
    applyEvent(state, events[cursor], dataset.ctx)
    cursor += 1
  }

  state.t = t
  return poseHandoffs(interpolate(state, t), dataset.handoffs)
}

/**
 * A live playhead. Holds the folded state plus the cursor into the event array so
 * normal playback never re-folds from a snapshot.
 */
export class Playhead {
  private readonly dataset: LoadedDataset
  private state: WorldState
  private cursor: number
  private currentT: number

  constructor(dataset: LoadedDataset, t: number = dataset.meta.focusStart) {
    this.dataset = dataset
    this.currentT = t
    this.state = worldStateAt(dataset, t)
    this.cursor = lastEventIndexAtOrBefore(dataset.events, t) + 1
  }

  get t(): number {
    return this.currentT
  }

  /** The current world state. Read-only by contract; the scene must not mutate it. */
  get world(): WorldState {
    return this.state
  }

  /**
   * Advance to `t`. Steps forward incrementally when `t` is ahead of the playhead,
   * and rebuilds from a snapshot when it moves backward or jumps far enough that
   * the incremental path would be the slower of the two.
   */
  seek(t: number): WorldState {
    if (t < this.currentT) {
      return this.rebuild(t)
    }

    const events = this.dataset.events
    const targetIndex = lastEventIndexAtOrBefore(events, t) + 1
    const eventsToApply = targetIndex - this.cursor

    // A forward jump that would cross more events than a snapshot rebuild costs is
    // cheaper to rebuild. The snapshot interval bounds the rebuild at roughly the
    // number of events in one interval.
    if (eventsToApply > FORWARD_REBUILD_THRESHOLD) {
      return this.rebuild(t)
    }

    while (this.cursor < events.length && events[this.cursor].ts <= t) {
      applyEvent(this.state, events[this.cursor], this.dataset.ctx)
      this.cursor += 1
    }

    this.currentT = t
    this.state.t = t
    return poseHandoffs(interpolate(this.state, t), this.dataset.handoffs)
  }

  /** Force a snapshot rebuild — used on seek, reverse, and dataset swap. */
  rebuild(t: number): WorldState {
    this.currentT = t
    this.state = worldStateAt(this.dataset, t)
    this.cursor = lastEventIndexAtOrBefore(this.dataset.events, t) + 1
    return this.state
  }
}

/**
 * Above this many pending events, rebuilding from the nearest snapshot beats
 * stepping forward. Sized to about one snapshot interval of events.
 */
const FORWARD_REBUILD_THRESHOLD = 4000
