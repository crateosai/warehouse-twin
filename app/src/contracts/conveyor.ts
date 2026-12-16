import { BeltPath, readBeltDimensions } from './belt-path.ts'
import type { ComponentModule, WarehouseComponent } from './component.ts'

export const conveyor: ComponentModule = {
  kind: 'conveyor',
  events: [{ type: 'CONVEY', required: false }],
  read(id, definition, locations): WarehouseComponent {
    const name = `component ${id}`
    const dimensions = readBeltDimensions(name, definition)
    const belt = new BeltPath(name, definition.fromLocation, definition.toLocation, definition.path, dimensions, locations)
    return {
      id,
      kind: 'conveyor',
      belts: [belt.geometry],
      eventProblem: event => belt.eventProblem(`conveyor ${id}`, event),
      withMotion: event => belt.withMotion(event),
    }
  },
}
