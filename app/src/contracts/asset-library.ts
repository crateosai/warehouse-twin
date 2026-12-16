import type { Vec3 } from './replay.ts'

export const MODEL_ID = /^[a-z0-9]+(?:-[a-z0-9]+)*$/

export interface ModelEntry {
  id: string
  label: string
  license: 'Apache-2.0'
  source: string[]
}

export interface ModelPlacement {
  id: string
  model: string
  position: Vec3
  yawDegrees?: number
}

const object = (value: unknown): value is Record<string, unknown> => Boolean(value) && typeof value === 'object' && !Array.isArray(value)
const text = (value: unknown): value is string => typeof value === 'string' && value.trim().length > 0
const modelId = (value: unknown): value is string => text(value) && MODEL_ID.test(value)
const position = (value: unknown): value is Vec3 => Array.isArray(value) && value.length === 3 && value.every(Number.isFinite)

export function readAssetLibrary(input: unknown): ModelEntry[] {
  if (!object(input) || input.version !== 1 || !Array.isArray(input.models)) throw new Error('Expected model library version 1')
  const ids = new Set<string>()
  return input.models.map((entry, index): ModelEntry => {
    if (!object(entry) || !modelId(entry.id) || !text(entry.label) || entry.license !== 'Apache-2.0' ||
      !Array.isArray(entry.source) || !entry.source.length || !entry.source.every(text)) {
      throw new Error(`Invalid model library entry ${index + 1}`)
    }
    if (ids.has(entry.id)) throw new Error(`Duplicate model ID ${entry.id}`)
    ids.add(entry.id)
    return { id: entry.id, label: entry.label, license: entry.license, source: entry.source }
  })
}

export function readModelPlacements(input: unknown): ModelPlacement[] {
  if (input === undefined) return []
  if (!Array.isArray(input)) throw new Error('layout.models must be an array')
  const ids = new Set<string>()
  return input.map((entry, index): ModelPlacement => {
    if (!object(entry) || !text(entry.id) || !modelId(entry.model) || !position(entry.position) ||
      (entry.yawDegrees !== undefined && (typeof entry.yawDegrees !== 'number' || !Number.isFinite(entry.yawDegrees)))) {
      throw new Error(`Invalid model placement ${index + 1}`)
    }
    if (ids.has(entry.id)) throw new Error(`Duplicate model placement ${entry.id}`)
    ids.add(entry.id)
    return { id: entry.id, model: entry.model, position: entry.position, yawDegrees: entry.yawDegrees }
  })
}
