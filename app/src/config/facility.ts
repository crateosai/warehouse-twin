/**
 * Digital Twin — the few facts about a building that are not the building.
 *
 * The building itself — its outline, doors, racking, yard, views — is carried in each
 * bundle's `meta.layout` and read by `config/layout.ts`. What is left here is the same for
 * every site: playback speeds, zone names, and the shape of a camera view.
 */

import type { Vec3 } from '../contracts/replay'

export const SPEEDS = [1, 6, 60, 240] as const
export type Speed = (typeof SPEEDS)[number]

// Speeds are not mirrored here. They are not read from the bundle either: motion is a
// closed-form function of each event's own baked path and duration, so the renderer never
// needs a speed at all — the generator already spent it. `meta.params` carries them as
// provenance only.

export const ZONES = {
  R1: 'Receiving',
  PR: 'Storage',
  PK: 'Pack',
  SS: 'Sortation & Ship',
  YD: 'Yard',
} as const

export type ZoneCode = keyof typeof ZONES

/** Preset cameras. `target` is what the orbit control looks at. */
export interface CameraPreset {
  id: string
  label: string
  position: Vec3
  target: Vec3
  /** Aggregate evidence for imported views; absent on authored synthetic views. */
  evidence?: Record<string, unknown>
}
