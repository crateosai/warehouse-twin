import { dimensionReview } from '../app/src/contracts/dimensions.ts'
import { createHash } from 'node:crypto'
import { readFile, writeFile, mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import { parse } from 'csv-parse/sync'
import { unzipSync } from 'fflate'
import { layoutContentHash } from '../app/src/contracts/validate-dataset.ts'
import { readFacility } from '../app/src/contracts/warehouse.ts'
import { describeCsvFacility, importCsv } from '../app/src/datasource/csv.ts'
import { validateReplayBundle, replayBundleFiles } from '../app/src/datasource/bundle-files.ts'

const [, , archive, mapping, output] = process.argv
const requireValue = (ok, message) => {
  if (!ok) throw Error(message)
}
requireValue(
  archive && mapping && output && process.argv.length === 5,
  'Usage: npm run build:handoff -- <ZIP> <reviewed mapping.json> <new output directory>',
)
const source = await readFile(archive)
const digest = (data) => createHash('sha256').update(data).digest('hex')
const map = JSON.parse(await readFile(mapping, 'utf8'))
const record = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
requireValue(
  map.version === 1 &&
    map.scope === 'confirmed-unit-picks' &&
    map.decision?.trim() &&
    typeof map.synthetic === 'boolean',
  'Confirm scope, owner decision and synthetic status before building',
)
requireValue(
  map.archiveSha256 === digest(source),
  'Review these files first. Set archiveSha256 to ' + digest(source) + ' only after reviewing this ZIP.',
)
let size = 0
const files = unzipSync(source, {
  filter: (entry) => {
    size += entry.originalSize
    requireValue(size <= 130 * 1024 * 1024, 'Handoff exceeds the size limit')
    return true
  },
})
const manifest = JSON.parse(Buffer.from(files['manifest.json']).toString())
requireValue(manifest.version === 1 && Array.isArray(manifest.files), 'Unknown handoff format')
function input(filename) {
  const entries = manifest.files.filter((f) => f.name === filename)
  requireValue(entries.length === 1, 'Missing or ambiguous file: ' + filename)
  const [{ path, bytes }] = entries
  requireValue(path.startsWith('inputs/') && files[path]?.length === bytes, 'Invalid input: ' + filename)
  return files[path]
}
requireValue(
  record(map), 'Mapping must be a JSON object',
)
const { site, name, timeZone, columns, plan } = map
requireValue(
  record(plan) && typeof plan.file === 'string' && Array.isArray(plan.boundsPx) &&
    plan.boundsPx.length === 4 && record(plan.racksPx) && record(columns),
  'Mapping requires a floor plan and a CSV column map',
)
input(plan.file)
const [left, top, right, bottom] = plan.boundsPx
const { widthM: w, depthM: d, ceilingM: h, rackHeightM: height } = plan
requireValue(
  [w, d, h, height].every((n) => Number.isFinite(n) && n > 0) &&
    height <= h &&
    [left, top, right, bottom].every(Number.isFinite) &&
    right > left &&
    bottom > top,
  'Invalid plan dimensions',
)
const dx = w / (right - left),
  dz = d / (bottom - top)
requireValue(Math.abs(dx / dz - 1) < 0.02, 'Scale mismatch between the two plan axes')
requireValue(
  ['installed', 'proposed'].includes(plan.status) && plan.revision,
  'Confirm drawing status and revision',
)
const locations = Object.create(null)
function place(id, u, v, type) {
  requireValue(
    id.trim() &&
      !id.includes('|') &&
      !Object.hasOwn(locations, id) &&
      Number.isFinite(u) &&
      Number.isFinite(v) &&
      u >= left &&
      u <= right &&
      v >= top &&
      v <= bottom,
    'Invalid location ' + id,
  )
  const pos = [(right - u) * dx, 0, (bottom - v) * dz]
  locations[id] = { id, type, zone: type === 'EACH_PICK' ? 'Storage' : id, pos }
  return pos
}
const bays = Object.entries(plan.racksPx).map(([id, [x0, y0, x1, y1]]) => {
  requireValue(
    [x0, y0, x1, y1].every(Number.isFinite) &&
      x1 > x0 &&
      y1 > y0 &&
      x0 >= left &&
      x1 <= right &&
      y0 >= top &&
      y1 <= bottom,
    'Invalid rack ' + id,
  )
  return {
    id,
    position: place(id, (x0 + x1) / 2, (y0 + y1) / 2, 'EACH_PICK'),
    size: [(x1 - x0) * dx, height, (y1 - y0) * dz],
    locationIds: [id],
    levels: [{ kind: 'shelf', y: 0, locationIds: [id] }],
  }
})
for (const [id, [u, v]] of Object.entries(plan.exitPx ?? {})) place(id, u, v, 'DOCK_OUT')
const inventory = Object.create(null),
  skus = Object.create(null),
  closing = Object.create(null)
const required = ['id', 'time', 'bin', 'sku', 'quantity', 'opening'].map((k) => columns[k])
requireValue(required.every(Boolean) && new Set(required).size === 6, 'Map six distinct columns')
const rows = parse(input(map.csv), {
  bom: true,
  trim: true,
  skip_empty_lines: true,
  columns: (header) => {
    requireValue(
      new Set(header).size === header.length && required.every((k) => header.includes(k)),
      'Missing or duplicate export columns',
    )
    return header
  },
})
requireValue(rows.length, 'No confirmed picks')
const quote = (value) => '"' + value.replaceAll('"', '""') + '"'
const times = []
let picked = 0
const csv = ['event_id,event_time,event_type,system,from_location,sku,quantity']
for (const [i, row] of rows.entries()) {
  const [id, time, bin, sku, qty, opening] = required.map((key) => row[key])
  const key = bin + '|' + sku
  const problem = (msg) => 'Record ' + (i + 1) + ' (' + id + '): ' + msg
  requireValue(locations[bin]?.type === 'EACH_PICK', problem('Unmatched bin ' + bin))
  requireValue(
    id && sku && !sku.includes('|') && Number.isFinite(Date.parse(time)),
    problem('Missing ID, SKU or timestamp'),
  )
  requireValue(
    [qty, opening].every((n) => /^\d+$/.test(n) && Number.isSafeInteger(+n)) && +qty > 0,
    problem('Expected whole units and opening stock'),
  )
  requireValue(!(key in inventory) || inventory[key] === +opening, problem('Inconsistent opening balance'))
  inventory[key] = +opening
  closing[key] = (closing[key] ?? +opening) - Number(qty)
  skus[sku] = { id: sku, pickUnit: 'EACH' }
  picked += Number(qty)
  times.push(Date.parse(time))
  csv.push([id, time, 'PICK_CONFIRM', 'WMS', bin, sku, qty].map(quote).join(','))
}
const windowStart = times.reduce((a, b) => Math.min(a, b)) - 1000
const windowEnd = times.reduce((a, b) => Math.max(a, b)) + 1000
const layout = {
  mode: 'site-map',
  source: { kind: 'drawing', reference: plan.file + ' ' + plan.revision, status: plan.status },
  outline: [
    [0, 0],
    [w, 0],
    [w, d],
    [0, d],
  ],
  storage: { bays },
  views: [
    {
      id: 'overview',
      label: 'Overview',
      position: [w * 0.5, Math.max(w, d) * 0.95, -d * 0.6],
      target: [w / 2, 0, d / 2],
    },
  ],
}
const original = readFacility({
  version: '1.0.0',
  site,
  name,
  units: 'm',
  timeZone,
  master: {
    facility: {
      id: site,
      name,
      size: [w, h, d],
      zones: [...new Set(Object.values(locations).map((loc) => loc.zone))],
    },
    locations,
    inventory,
    skus,
    orders: {},
    resources: {},
    loads: {},
    trailers: {},
  },
  meta: {
    version: '1.0.0',
    facilityId: site,
    layout,
    layoutHash: layoutContentHash(layout),
    windowStart,
    windowEnd,
    focusStart: windowStart,
    focusEnd: windowEnd,
    generatedAt: new Date(windowEnd).toISOString(),
    tickMs: 100,
    encoding: 'identity',
    params: { speeds: {}, mast: {} },
    grounding: { layout: 'derived', inventory: 'observed', orders: 'modeled', resources: 'modeled' },
  },
})
const events = await importCsv(csv.join('\n'), original)
const facility = describeCsvFacility(original, events, digest(JSON.stringify({ events, original })))
const unavailable = {
  supported: false,
  classification: 'unavailable',
  reason: 'The export contains confirmed picks only.',
}
facility.meta.presentation = {
  schemaVersion: '1.0.0',
  features: {
    waveLifecycle: { supported: false },
    focusWindow: { supported: false },
    physicalMotion: unavailable,
    analysisOverlays: {
      density: {
        supported: true,
        classification: 'pick visits',
        reason: 'One visit per confirmed pick at a mapped bin.',
      },
      traffic: unavailable,
      congestion: unavailable,
    },
  },
  views: { count: layout.views.length, source: 'drawing' },
}
if (map.synthetic) {
  for (const k of Object.keys(facility.meta.grounding)) facility.meta.grounding[k] = 'synthetic'
  facility.meta.source.label = 'Synthetic WMS export'
}
const bundle = { 'facility.json': facility, 'events.epcis.json': events, 'handling.json': [] }
const serialize = (value) => Buffer.from(JSON.stringify(value, null, 2) + '\n')
await validateReplayBundle(replayBundleFiles(async (name) => serialize(bundle[name])))
await mkdir(output, { mode: 0o700 })
for (const [name, value] of Object.entries(bundle))
  await writeFile(join(output, name), serialize(value), { flag: 'wx', mode: 0o600 })
const report = {
  dimensionReview: dimensionReview(layout),
  mapping: map,
  files: manifest.files.map((f) => f.name),
  records: rows.length,
  picked,
  closing,
  positions: Object.values(locations).map(({ id, pos }) => ({ id, pos })),
  assumptions: [
    'Origin at lower right, +X left and +Z up the drawing, with the camera facing +Z',
    'First shelf drawn at ground level',
    'No inferred routes, operators or orders',
  ],
}
await writeFile(join(output, 'coverage.json'), serialize(report), { flag: 'wx', mode: 0o600 })
console.log(JSON.stringify({ site, records: rows.length, picked, closing, dimensionReview: report.dimensionReview }))
