import { hasPickPayloadUnit } from '../contracts/pick-units.ts'
import { parse } from 'csv-parse/browser/esm/sync'
import { parseEventTime } from '../contracts/event-time.ts'
import type { EventPayload, EventRefs, EventType, System, TwinEvent } from '../contracts/replay.ts'
import { readEvents, validSiteOffset, warehouseTimeZone, writeEvents, type EpcisEventDocument, type FacilityDocument } from '../contracts/warehouse.ts'

const required = ['event_id', 'event_time', 'event_type', 'system']
/** Columns the importer maps to event fields. Any other column is kept in `payload.attributes`. */
const mapped = new Set([
  ...required, 'site', 'event_time_zone_offset', 'actor', 'from_location', 'to_location',
  'sku', 'quantity', 'duration_ms', 'references', 'details',
])
const pickUnitMessage =
  "PICK_CONFIRM quantity must be a whole count in the item's lowest pickable unit, without a unit of measure. " +
  "Convert case or pallet quantities with the item's pack quantities (unitsPerCase, casesPerPallet) before import and remove the uom value"
const timestamp = /^\d{4}-\d{2}-\d{2}T\d\d:\d\d:\d\d(?:\.\d{1,3})?(?:Z|[+-]\d\d:\d\d)$/

function siteOffsetAt(format: Intl.DateTimeFormat | undefined, ts: number, supplied: string | undefined) {
  const zone = format?.formatToParts(ts).find(part => part.type === 'timeZoneName')?.value
  const calculated = zone === 'GMT' ? '+00:00' : zone?.slice(3)
  if (supplied && (!validSiteOffset(supplied) || (calculated !== undefined && supplied !== calculated))) {
    throw new Error('event_time_zone_offset is invalid or disagrees with the facility time zone')
  }
  if (supplied) return supplied
  if (validSiteOffset(calculated)) return calculated
  throw new Error('provide facility timeZone or event_time_zone_offset for the warehouse')
}
const number = (value: string | undefined, label: string) => {
  const result = value === undefined || value === '' ? undefined : Number(value)
  if (result !== undefined && (!Number.isFinite(result) || result < 0)) throw new Error(`${label} must be a non-negative number`)
  return result
}

function fields<T extends object>(value: string | undefined, label: string): T {
  if (!value) return {} as T
  const parsed: unknown = JSON.parse(value)
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error(`${label} must be a JSON object`)
  return parsed as T
}

/**
 * Extra columns travel with the event as text, keyed by their header, so a source attribute
 * the replay does not read (a lot, a reason code, a container) is still in the bundle. Empty
 * cells are omitted. A column may also arrive through `details.attributes`; the two must agree.
 */
function columnAttributes(row: Record<string, string>, extras: readonly string[], supplied: unknown) {
  const filled = extras.filter(column => row[column] !== undefined && row[column] !== '')
  if (!filled.length) return supplied
  if (supplied !== undefined && (!supplied || typeof supplied !== 'object' || Array.isArray(supplied))) {
    throw new Error('details.attributes must be a JSON object when the CSV has extra columns')
  }
  const attributes = new Map(Object.entries(supplied ?? {}))
  for (const column of filled) {
    if (attributes.has(column) && attributes.get(column) !== row[column]) {
      throw new Error(`column ${column} disagrees with details.attributes`)
    }
    attributes.set(column, row[column])
  }
  return Object.fromEntries(attributes)
}

export async function importCsv(input: string, facility: FacilityDocument) {
  let extras: string[] = []
  const rows: Record<string, string>[] = parse(input, {
    bom: true,
    trim: true,
    skip_empty_lines: true,
    columns: (header: string[]) => {
      if (new Set(header).size !== header.length) throw new Error('CSV has duplicate column names')
      const missing = required.filter(column => !header.includes(column))
      if (missing.length) throw new Error(`CSV is missing columns: ${missing.join(', ')}`)
      extras = header.filter(column => !mapped.has(column))
      return header
    },
  })
  if (!rows.length) throw new Error('CSV contains no event records')

  const timeZone = facility.timeZone ?? warehouseTimeZone(facility.meta)
  const localClock = timeZone ? new Intl.DateTimeFormat('en-US', { timeZone, timeZoneName: 'longOffset' }) : undefined
  const offsets = new Map<string, string>()
  const events = rows.map((row, index): TwinEvent => {
    try {
      if (required.some(column => !row[column])) throw new Error('missing a required value')
      if (offsets.has(row.event_id)) throw new Error('duplicate event ID')
      if (row.site && row.site !== facility.site) throw new Error(`unknown site ${row.site}`)
      const ts = parseEventTime(row.event_time)
      if (!timestamp.test(row.event_time) || ts === undefined) throw new Error('event_time must have a valid ISO timestamp and zone offset')

      const refs = fields<EventRefs>(row.references, 'references')
      if (row.sku) {
        if (refs.sku !== undefined && refs.sku !== row.sku) throw new Error('sku disagrees with references.sku')
        refs.sku = row.sku
      }
      const payload = fields<EventPayload>(row.details, 'details')
      const attributes = columnAttributes(row, extras, payload.attributes)
      if (attributes !== undefined) payload.attributes = attributes
      const qty = number(row.quantity, 'quantity')
      if (qty !== undefined) {
        if (payload.qty !== undefined && payload.qty !== qty) throw new Error('quantity disagrees with details.qty')
        payload.qty = qty
      }
      if (row.event_type === 'PICK_CONFIRM') {
        if (!row.from_location || !refs.sku || payload.qty === undefined) {
          throw new Error('PICK_CONFIRM requires from_location, sku, and quantity')
        }
        if (hasPickPayloadUnit(payload)) throw new Error(pickUnitMessage)
      }
      offsets.set(row.event_id, siteOffsetAt(localClock, ts, row.event_time_zone_offset))
      return {
        id: row.event_id, type: row.event_type as EventType, ts, system: row.system as System, refs,
        actorId: row.actor || undefined, fromLoc: row.from_location || undefined, toLoc: row.to_location || undefined,
        durMs: number(row.duration_ms, 'duration_ms'), payload,
      }
    } catch (error) {
      throw new Error(`CSV record ${index + 1} (${row.event_id || 'missing event ID'}): ${error instanceof Error ? error.message : String(error)}`)
    }
  })
  events.sort((a, b) => a.ts - b.ts || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))
  const source = new TextEncoder().encode(JSON.stringify(['csv', facility.site, facility.eventSource]))
  const digest = await crypto.subtle.digest('SHA-256', source)
  const sourceId = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
  const document = writeEvents(events, facility, facility.meta.windowEnd, sourceId, offsets)
  readEvents(document, facility)
  return document
}

export function describeCsvFacility(facility: FacilityDocument, events: EpcisEventDocument, datasetId: string): FacilityDocument {
  const { meta, master, site } = facility
  const { windowStart, windowEnd, tickMs, version, layoutHash, layout, params } = meta
  const { eventList } = events.epcisBody
  return {
    ...facility,
    timeZone: facility.timeZone ?? warehouseTimeZone(meta),
    meta: {
      windowStart, windowEnd, focusStart: Date.parse(eventList[0].eventTime), focusEnd: windowEnd,
      tickMs, version, layoutHash, layout, params, facilityId: site, encoding: 'identity',
      generatedAt: events.creationDate,
      source: { kind: 'imported', adapter: 'csv', adapterVersion: '1.0.0', datasetId, label: 'CSV import', timezone: facility.timeZone ?? warehouseTimeZone(meta) },
      counts: {
        events: eventList.length,
        orders: Object.keys(master.orders).length,
        orderLines: Object.values(master.orders).reduce((sum, order) => sum + order.lines.length, 0),
        handlingTasks: 0,
        skus: Object.keys(master.skus).length,
        locations: Object.keys(master.locations).length,
      },
      grounding: {
        layout: meta.grounding?.layout ?? (meta.source?.kind === 'imported' ? 'modeled' : 'synthetic'),
        inventory: meta.grounding?.inventory ?? (meta.source?.kind === 'imported' ? 'modeled' : 'synthetic'),
        orders: meta.grounding?.orders ?? (meta.source?.kind === 'imported' ? 'modeled' : 'synthetic'),
        resources: meta.grounding?.resources ?? (meta.source?.kind === 'imported' ? 'modeled' : 'synthetic'),
        timestamps: 'derived',
        motion: 'modeled',
      },
    },
  }
}
