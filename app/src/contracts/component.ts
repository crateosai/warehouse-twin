import type { EventType, MasterData, TwinEvent, Vec3 } from './replay.ts'

export interface BeltGeometry {
  path: Vec3[]
  width: number
  clearance: number
}

/** Headless capabilities of one configured component. The viewer supplies materials and meshes. */
export interface WarehouseComponent {
  id: string
  kind: string
  belts?: readonly BeltGeometry[]
  eventProblem(event: TwinEvent): string | undefined
  bundleProblem?(master: MasterData, events: readonly TwinEvent[]): string | undefined
  withMotion(event: TwinEvent): TwinEvent
}

export interface ComponentModule {
  kind: string
  events: readonly { type: EventType; required: boolean }[]
  read(id: string, value: Record<string, unknown>, locations: MasterData['locations']): WarehouseComponent
}

export const identifier = (value: unknown): value is string => typeof value === 'string' && value.trim().length > 0
export const positive = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value > 0
export const position = (value: unknown): value is Vec3 => Array.isArray(value) && value.length === 3 && value.every(Number.isFinite)
export const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
