import { position, record, positive } from './component.ts'
import type { LayoutMeta, Vec3 } from './replay.ts'

// Twin's modeling ranges, in metres. Outliers need review against the source drawing.
export const dimensions = {
  shelving: { span: [0.45, 1.25], depth: [0.3, 0.6], height: [0.65, 2.1] },
  palletRack: { span: [0.8, 3.6], depth: [0.7, 1.6], pitch: [0.5, 4] },
  pallet: { span: [0.6, 1.2], depth: [0.5, 1.2] },
  carton: { span: [0.08, 0.46], depth: [0.1, 0.45], height: [0.08, 0.32] },
  bin: { span: [0.12, 0.32], depth: [0.15, 0.4], height: [0.08, 0.18] },
  tote: { span: [0.2, 0.8], depth: [0.15, 0.6], height: [0.1, 0.5] },
  conveyor: { width: [0.15, 2.5] },
  sorter: { width: [0.15, 2.5] },
  shuttle: { pitch: [0.2, 2], track: [0.15, 2.5] },
  pack: { span: [0.6, 6], height: [0.5, 1.5], depth: [0.4, 3] },
} as const

export function planRows(width: number, length: number, family: 'shelving' | 'palletRack') {
  const alongX = width >= length
  const span = Math.max(width, length)
  const depth = Math.min(width, length)
  const spec = dimensions[family]
  const count = Math.max(1, Math.ceil((span - 1e-6) / spec.span[1]))
  if (!positive(span) || !positive(depth) || count > 256) throw Error('Check storage scale and units in metres.')
  const paired = depth > spec.depth[1] + 1e-6
  const rowDepth = Math.min(paired ? depth / 2 : depth, spec.depth[1])
  return {
    alongX,
    count,
    span: span / count,
    depth: rowDepth,
    offsets: paired ? [(rowDepth - depth) / 2, (depth - rowDepth) / 2] : [0],
  }
}

export function* storageModules(position: Vec3, size: Vec3, family: 'shelving' | 'palletRack') {
  const plan = planRows(size[0], size[2], family)
  for (const offset of plan.offsets) {
    for (let i = 0; i < plan.count; i++) {
      const shift = (i - (plan.count - 1) / 2) * plan.span
      const x = position[0] + (plan.alongX ? shift : offset)
      const z = position[2] + (plan.alongX ? offset : shift)
      yield {
        x,
        z,
        alongX: plan.alongX,
        span: plan.span,
        depth: plan.depth,
        sx: plan.alongX ? plan.span : plan.depth,
        sz: plan.alongX ? plan.depth : plan.span,
      }
    }
  }
}

export function dimensionReview(layout?: LayoutMeta) {
  const warnings: string[] = []
  const check = (name: string, value: unknown, [min, max]: readonly number[]) => {
    if (value === undefined) return
    if (!positive(value)) throw Error(name + ' requires a positive dimension in metres.')
    if (value < min || value > max)
      warnings.push(
        name + ' is ' + value + ' m. Check against the drawing (Twin range ' + min + '–' + max + ' m).',
      )
  }
  const storage = record(layout?.storage) ? layout.storage : {}
  check('Rack span', storage.bay_width, dimensions.palletRack.span)
  check('Rack depth', storage.bay_depth, dimensions.palletRack.depth)
  check('Rack pitch', storage.level_height, dimensions.palletRack.pitch)
  planRows(
    positive(storage.bay_width) ? storage.bay_width : 2.7,
    positive(storage.bay_depth) ? storage.bay_depth : 1.2,
    'shelving',
  )
  const footprints = storage.bays ?? layout?.rackRuns
  let sections = 0
  if (Array.isArray(footprints))
    for (const area of footprints) {
      if (!record(area) || !position(area.size) || !area.size.every(positive) || !position(area.position))
        throw Error('Storage footprint ' + (record(area) ? area.id : '') + ' requires a finite position and positive dimensions in metres.')
      const [w, h, d] = area.size
      const family =
        Array.isArray(area.levels) &&
        area.levels.length &&
        !area.levels.some((l) => record(l) && l.kind === 'shelf')
          ? 'palletRack'
          : 'shelving'
      const plan = planRows(w, d, family)
      const count = plan.count * plan.offsets.length
      sections += count
      if (sections > 50000) throw Error('Storage exceeds 50,000 physical bays. Check footprint scale.')
      if (count > 1)
        warnings.push(
          area.id +
            ': treating ' +
            w +
            ' × ' +
            d +
            ' m as a footprint with ' +
            count +
            ' inferred sections. Confirm the arrangement.',
        )
      check(area.id + ' section span', plan.span, dimensions[family].span)
      check(area.id + ' section depth', plan.depth, dimensions[family].depth)
      if (family === 'shelving') check(area.id + ' shelf height', h, dimensions.shelving.height)
    }
  if (record(layout?.pack) && position(layout.pack.benchSize)) {
    const [x, y, z] = layout.pack.benchSize
    check('Pack bench span', x, dimensions.pack.span)
    check('Pack bench height', y, dimensions.pack.height)
    check('Pack bench depth', z, dimensions.pack.depth)
  }
  if (Array.isArray(layout?.components))
    for (const c of layout.components) {
      if (!record(c)) continue
      if (c.kind === 'conveyor' || c.kind === 'sorter')
        check(String(c.id) + ' belt width', c.width, dimensions[c.kind].width)
      if (c.kind === 'shuttle-storage' && record(c.geometry)) {
        const g = c.geometry
        check(c.id + ' level pitch', g.levelPitch, dimensions.shuttle.pitch)
        check(c.id + ' position pitch', g.positionPitch, dimensions.shuttle.pitch)
        if (position(g.tote)) {
          check(c.id + ' tote span', g.tote[0], dimensions.tote.span)
          check(c.id + ' tote height', g.tote[1], dimensions.tote.height)
          check(c.id + ' tote depth', g.tote[2], dimensions.tote.depth)
        }
        if (Array.isArray(g.tracks))
          for (const t of g.tracks) if (record(t)) check(c.id + ' track width', t.width, dimensions.shuttle.track)
      }
    }
  return warnings
}
