import { identifier, record, type ComponentModule, type WarehouseComponent } from './component.ts'
import { conveyor } from './conveyor.ts'
import { equipmentStates, type EquipmentState } from './equipment.ts'
import type { EventType, MasterData, TwinEvent } from './replay.ts'
import { sorter } from './sorter.ts'
import { shuttleStorage } from './shuttle-storage.ts'

export type FacilityComponents = ReadonlyMap<string, WarehouseComponent>

export function createComponentRegistry(modules: readonly ComponentModule[]) {
  const byKind = new Map<string, ComponentModule>()
  const byEvent = new Map<EventType, { kind: string; required: boolean }>()
  for (const module of modules) {
    if (byKind.has(module.kind)) throw new Error(`Duplicate component kind ${module.kind}`)
    byKind.set(module.kind, module)
    for (const event of module.events) {
      if (byEvent.has(event.type) || event.type === 'EQUIPMENT_STATE') throw new Error(`Duplicate component event ${event.type}`)
      byEvent.set(event.type, { kind: module.kind, required: event.required })
    }
  }

  function read(input: unknown, locations: MasterData['locations']): FacilityComponents {
    const components = new Map<string, WarehouseComponent>()
    if (input === undefined) return components
    if (!Array.isArray(input)) throw new Error('layout.components must be an array')
    for (const [index, value] of input.entries()) {
      if (!record(value) || !identifier(value.id)) throw new Error(`layout.components[${index}] needs an ID`)
      if (components.has(value.id)) throw new Error(`component ${value.id}: duplicate ID`)
      const module = typeof value.kind === 'string' ? byKind.get(value.kind) : undefined
      if (!module) throw new Error(`component ${value.id}: unsupported kind ${String(value.kind)}`)
      const component = module.read(value.id, value, locations)
      if (component.id !== value.id || component.kind !== module.kind) throw new Error(`component ${value.id}: reader changed its ID or kind`)
      components.set(value.id, component)
    }
    return components
  }

  function eventProblem(event: TwinEvent, components: FacilityComponents): string | undefined {
    const { componentId } = event.refs
    if (event.type === 'EQUIPMENT_STATE') {
      if (!identifier(componentId) || !components.has(componentId)) return `unknown equipment component ${String(componentId)}`
      if (!equipmentStates.includes(event.payload?.equipmentState as EquipmentState)) return 'invalid equipment state'
      if (event.payload?.reason !== undefined && !identifier(event.payload.reason)) return 'equipment state reason must be text'
      return
    }
    const registration = byEvent.get(event.type)
    if (!registration) return
    if (componentId === undefined && !registration.required) return
    const component = identifier(componentId) ? components.get(componentId) : undefined
    if (!component) return `unknown ${registration.kind} component ${String(componentId)}`
    if (component.kind !== registration.kind) return `component ${component.id} is a ${component.kind}; ${event.type} needs ${registration.kind}`
    return component.eventProblem(event)
  }

  function withMotion(event: TwinEvent, components: FacilityComponents): TwinEvent {
    if (!event.refs.componentId || !byEvent.has(event.type)) return event
    return components.get(event.refs.componentId)?.withMotion(event) ?? event
  }

  function bundleProblems(master: MasterData, events: readonly TwinEvent[], components: FacilityComponents): string[] {
    const groups = new Map<string, TwinEvent[]>()
    for (const [id, component] of components) if (component.bundleProblem) groups.set(id, [])
    if (!groups.size) return []
    for (const event of events) {
      if (event.refs.componentId) groups.get(event.refs.componentId)?.push(event)
    }
    const problems: string[] = []
    for (const [id, group] of groups) {
      const problem = components.get(id)?.bundleProblem?.(master, group)
      if (problem) problems.push(problem)
    }
    return problems
  }

  return { read, eventProblem, bundleProblems, withMotion }
}

export const componentRegistry = createComponentRegistry([conveyor, sorter, shuttleStorage])
