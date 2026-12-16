import { dimensionReview } from '../app/src/contracts/dimensions.ts'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { gzipSync, gunzipSync } from 'node:zlib'
import { layoutContentHash } from '../app/src/contracts/validate-dataset.ts'
import { describeFacility, writeEvents } from '../app/src/contracts/warehouse.ts'
import { replayBundleFiles, validateReplayBundle } from '../app/src/datasource/bundle-files.ts'

const [, , input, output] = process.argv
if (!input || !output || process.argv.length !== 4) {
  console.error('Usage: node scripts/prepare-study-replay.mjs <generated-study-day> <replay-directory>')
  process.exit(2)
}

const meta = JSON.parse(await readFile(join(input, 'meta.json'), 'utf8'))
if (meta.orderBook?.kind !== 'store') throw new Error('Expected a generated store-order study day')
const read = async name => {
  const compressed = meta.encoding === 'gzip'
  const bytes = await readFile(join(input, `${name}.json${compressed ? '.gz' : ''}`))
  return JSON.parse(compressed ? gunzipSync(bytes) : bytes)
}
const [master, events, handling] = await Promise.all(['master', 'events', 'handling'].map(read))
const shuttle = meta.layout.asrsModule
if (shuttle) {
  const id = shuttle.storageId
  const component = {
    id, kind: 'shuttle-storage', storageLocation: id,
    positionCount: shuttle.aisleXs.length * 2 * shuttle.levels * shuttle.positions * shuttle.depths,
    pickStations: shuttle.stations.map(station => station.id),
    decantStations: shuttle.decant.map(station => ({ location: station.id, palletLocation: `${station.id}-PAL` })),
    geometry: {
      structure: shuttle.structure, openings: shuttle.openings, aisleXs: shuttle.aisleXs,
      levels: shuttle.levels, positions: shuttle.positions, depths: shuttle.depths,
      levelY0: shuttle.levelY0, levelPitch: shuttle.levelPitch, positionPitch: shuttle.positionPitch,
      depthDx: shuttle.depthDx, tote: shuttle.tote, lifts: shuttle.lifts, bufferZ: shuttle.bufferZ,
      tracks: shuttle.conveyor.runs.map(run => ({
        width: shuttle.conveyor.width,
        path: run.map(([x, z]) => [x, shuttle.conveyor.y, z]),
      })),
      counters: shuttle.stations.flatMap(station => station.cartons.map(([x, z]) => [x, shuttle.counter.y, z])),
    },
  }
  master.shuttleStorage = {
    [id]: { totes: master.asrs.totes.map(([number, position]) => ({ id: `TOTE-${String(number).padStart(5, '0')}`, position })) },
  }
  delete master.asrs
  meta.layout.outbound = shuttle.frontEnd
  delete meta.layout.asrsModule
  meta.layout.components = [...(meta.layout.components ?? []), component]
  for (const event of events) {
    if (['ASRS_MOVE', 'ASRS_DECANT', 'GTP_OPEN', 'ASRS_STAFF'].includes(event.type)) event.refs.componentId = id
    if (event.type === 'PICK_CONFIRM' && event.fromLoc === id && event.payload?.station) {
      event.payload.inventoryFrom = event.fromLoc
      event.fromLoc = event.payload.station
    }
  }
}

meta.layoutHash = layoutContentHash(meta.layout)
meta.encoding = 'gzip'
const facility = describeFacility({ meta, master })
const source = createHash('sha256').update(JSON.stringify([facility.site, events])).digest('hex')
for (const warning of dimensionReview(facility.meta.layout)) console.warn(warning)
const epcis = writeEvents(events, facility, meta.windowEnd, source)
const files = new Map([
  ['facility.json', Buffer.from(JSON.stringify(facility) + '\n')],
  ['events.epcis.json.gz', gzipSync(JSON.stringify(epcis))],
  ['handling.json.gz', gzipSync(JSON.stringify(handling))],
])
await validateReplayBundle(replayBundleFiles(async name => files.get(name)))
await mkdir(output, { recursive: true })
await Promise.all([...files].map(([name, bytes]) => writeFile(join(output, name), bytes)))
console.log(`${facility.site}: ${events.length} events and ${handling.length} handling records from order book ${meta.orderBook.digest}`)
