import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { parseEventTime } from '../app/src/contracts/event-time.ts'
import { readFacility, validSiteOffset, writeEvents } from '../app/src/contracts/warehouse.ts'

const DEMO_SOURCE = 'https://example.invalid/twin/live-demo'
const FIXTURE_SOURCE = 'https://example.invalid/wms/warehouse-ledger'
const PICK_FACE_TYPES = new Set(['EACH_PICK', 'CASE_PICK'])

export async function loadLiveFixtureFacility(path) {
  return readFacility(JSON.parse(await readFile(path, 'utf8')))
}

export function fixturePickFaces(facility, count = 100) {
  if (!Number.isSafeInteger(count) || count < 1) throw new Error('Pick face count must be a positive integer')
  const byLocation = new Map()
  const inventory = Object.entries(facility.master.inventory).sort(([left], [right]) => left < right ? -1 : Number(left > right))
  for (const [key, balance] of inventory) {
    const [location, sku] = key.split('|')
    const face = facility.master.locations[location]
    if (!face || !PICK_FACE_TYPES.has(face.type) || !facility.master.skus[sku] || balance < 1 || byLocation.has(location)) continue
    byLocation.set(location, { location, sku, zone: face.zone, unit: facility.master.skus[sku].pickUnit })
    if (byLocation.size === count) return [...byLocation.values()]
  }
  throw new Error(`Expected ${count} stocked pick faces, found ${byLocation.size}`)
}

function fixtureRecord(facility, { id, eventTime, location, sku, quantity, offset, source }) {
  const digest = createHash('sha256').update(source).digest('hex')
  const observations = writeEvents([{
    id, ts: eventTime, system: 'WMS', type: 'PICK_CONFIRM', fromLoc: location, refs: { sku }, payload: { qty: quantity },
  }], facility, eventTime, digest, new Map([[id, offset]]))
  return observations.epcisBody.eventList[0]
}

export function syntheticPick(facility, face, { runId, index, eventTime, quantity = 1 + index % 6 }) {
  if (!/^[a-zA-Z0-9_-]{1,48}$/.test(runId)) throw new Error('Run ID must contain 1 to 48 letters, digits, underscores, or hyphens')
  if (!Number.isSafeInteger(index) || index < 1) throw new Error('Pick index must be a positive integer')
  return fixtureRecord(facility, {
    id: `live-${runId}-${String(index).padStart(8, '0')}`,
    eventTime, location: face.location, sku: face.sku, quantity,
    offset: '+00:00', source: facility.eventSource ?? DEMO_SOURCE,
  })
}

export function mapWarehouseLedgerPick(facility, row) {
  const { message_id, distribution_center, confirmed_at, bin_code, item_code, picked } = row ?? {}
  const timestamp = typeof confirmed_at === 'string' && parseEventTime(confirmed_at)
  const offset = typeof confirmed_at === 'string' && (confirmed_at.endsWith('Z') ? '+00:00' : confirmed_at.slice(-6))
  if (distribution_center !== facility.site || typeof message_id !== 'string' || !/^[\w-]{1,48}$/.test(message_id) ||
    timestamp === false || timestamp === undefined || !validSiteOffset(offset)) {
    throw new Error('Ledger pick needs a stable message ID, a matching site, and a zoned confirmation time')
  }
  const location = typeof bin_code === 'string' && Object.hasOwn(facility.master.locations, bin_code) && facility.master.locations[bin_code]
  const sku = typeof item_code === 'string' && Object.hasOwn(facility.master.skus, item_code) && facility.master.skus[item_code]
  if (!location || !PICK_FACE_TYPES.has(location.type) || !sku || !picked ||
    !Number.isSafeInteger(picked.count) || picked.count < 1 || picked.unit !== sku.pickUnit) {
    throw new Error('Ledger pick needs a known pick face, an item, and positive whole units at the configured packaging level')
  }
  return fixtureRecord(facility, {
    id: `ledger-${message_id}`,
    eventTime: timestamp, location: bin_code, sku: item_code, quantity: picked.count, offset, source: FIXTURE_SOURCE,
  })
}
