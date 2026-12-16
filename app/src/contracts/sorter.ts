import { BeltPath, readBeltDimensions } from './belt-path.ts'
import { identifier, record, type ComponentModule, type WarehouseComponent } from './component.ts'

export const sorter: ComponentModule = {
  kind: 'sorter',
  events: [{ type: 'SORT_DIVERT', required: true }],
  read(id, definition, locations): WarehouseComponent {
    const name = `component ${id}`
    const dimensions = readBeltDimensions(name, definition)
    if (!Array.isArray(definition.branches) || definition.branches.length < 2) {
      throw new Error(`${name}: a sorter needs at least two output branches`)
    }
    const branches = new Map<string, BeltPath>()
    const destinations = new Set<string>()
    for (const [index, raw] of definition.branches.entries()) {
      if (!record(raw) || !identifier(raw.id)) throw new Error(`${name}: branch ${index + 1} needs an ID`)
      if (branches.has(raw.id)) throw new Error(`${name}: duplicate branch ${raw.id}`)
      const belt = new BeltPath(`${name} branch ${raw.id}`, definition.fromLocation, raw.toLocation, raw.path, dimensions, locations)
      if (destinations.has(belt.to)) throw new Error(`${name}: duplicate output ${belt.to}`)
      destinations.add(belt.to)
      branches.set(raw.id, belt)
    }
    return {
      id,
      kind: 'sorter',
      belts: Array.from(branches.values(), belt => belt.geometry),
      eventProblem(event) {
        const branch = branches.get(event.refs.laneId ?? '')
        if (!branch) return `sorter ${id}: unknown branch ${String(event.refs.laneId)}`
        return branch.eventProblem(`sorter ${id} branch ${event.refs.laneId}`, event)
      },
      withMotion(event) {
        return branches.get(event.refs.laneId ?? '')?.withMotion(event) ?? event
      },
    }
  },
}
