import { hasPickPayloadUnit, hasPickUnit } from './pick-units.ts'
import { orderLineIds, unknownEventReferences } from './event-references.ts'
import { parseEventTime } from './event-time.ts'
import { indexEpcisIdentifiers, mappedEpcisIdentifier, twinNamespace as namespace, validateEpcisIdentifiers, type EpcisIdentifiers } from './epcis-identifiers.ts'
import type { LivePick } from './live.ts'
import { EVENT_TYPES, HANDLING_TYPES, SYSTEMS, type Dataset, type DatasetMeta, type EventType, type HandlingTask, type MasterData, type System, type TwinEvent } from './replay.ts'
import { checkTimeline } from './validate-dataset.ts'

export const WAREHOUSE_VERSION = '1.0.0'
export const EPCIS_CONTEXT = 'https://ref.gs1.org/standards/epcis/2.0.1/epcis-context.jsonld'
const pickStep = 'https://ref.gs1.org/cbv/BizStep-picking'
const context = {
  twin: namespace,
  'twin:record': { '@id': namespace + 'record', '@type': '@json' },
}

type EventFields = Omit<TwinEvent, 'id' | 'ts' | 'type'>
type EpcisFields = {
  eventID: string
  eventTime: string
  eventTimeZoneOffset: string
  'twin:site': string
}
type PickObservation = EpcisFields & {
  type: 'ObjectEvent'
  action: 'OBSERVE'
  bizStep: typeof pickStep
  readPoint: { id: string }
  quantityList: [{ epcClass: string; quantity: number }]
  'twin:record': EventFields
}
type WarehouseExtension = EpcisFields & {
  type: 'twin:ReplayEvent'
  'twin:record': EventFields & { type: EventType }
}

export interface EpcisEventDocument {
  '@context': [string, typeof context]
  type: 'EPCISDocument'
  schemaVersion: '2.0'
  creationDate: string
  'twin:warehouseVersion': typeof WAREHOUSE_VERSION
  epcisBody: { eventList: (PickObservation | WarehouseExtension)[] }
}

export interface FacilityDocument {
  version: typeof WAREHOUSE_VERSION
  site: string
  units: 'm'
  timeZone?: string
  eventSource?: string
  epcisIdentifiers?: EpcisIdentifiers
  meta: DatasetMeta
  master: MasterData
}

export function describeFacility({ meta, master }: Pick<Dataset, 'meta' | 'master'>): FacilityDocument {
  return { version: WAREHOUSE_VERSION, site: master.facility.id, units: 'm', timeZone: warehouseTimeZone(meta), meta, master }
}

export function warehouseTimeZone(meta: DatasetMeta): string | undefined {
  if (meta.source?.adapter === 'csv') return undefined
  return meta.source?.timezone ?? (meta.seed === undefined ? undefined : 'UTC')
}

type ObjectValue = Record<string, unknown>
const object = (value: unknown): value is ObjectValue => !!value && typeof value === 'object' && !Array.isArray(value)
const text = (value: unknown): value is string => typeof value === 'string' && value.length > 0
const nonnegative = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0
const position = (value: unknown): boolean => Array.isArray(value) && value.length === 3 && value.every(Number.isFinite)
const iso = (epochMs: number) => new Date(epochMs).toISOString()
const uri = (kind: string, id: string) => namespace + kind + ':' + encodeURIComponent(id)
const eventPrefix = namespace + 'event:'
const sourceDigest = /^[a-f0-9]{64}$/
export const validSiteOffset = (value: unknown): value is string =>
  text(value) && /^[+-](?:(?:0\d|1[0-3]):[0-5]\d|14:00)$/.test(value)

function identifier(kind: string, value: unknown): string {
  const prefix = namespace + kind + ':'
  if (!text(value) || !value.startsWith(prefix) || value.length === prefix.length) {
    throw new Error(`expected a Twin ${kind} identifier`)
  }
  const id = decodeURIComponent(value.slice(prefix.length))
  if (uri(kind, id) !== value) throw new Error(`noncanonical ${kind} identifier ${value}`)
  return id
}

function eventIdentifier(value: unknown): string {
  if (text(value) && value.startsWith(eventPrefix)) {
    const scoped = /^[a-f0-9]{64}:[A-Z]+:-?\d+:(.+)$/.exec(value.slice(eventPrefix.length))
    if (scoped) return identifier('event', eventPrefix + scoped[1])
  }
  return identifier('event', value)
}

function problem(message: string): never {
  throw new Error(message)
}

export function readFacility(input: unknown): FacilityDocument {
  if (!object(input) || input.version !== WAREHOUSE_VERSION || input.units !== 'm' || !text(input.site)) {
    return problem(`Facility must declare version ${WAREHOUSE_VERSION}, site, and metre units`)
  }
  const { master, meta, site } = input
  if (input.eventSource !== undefined && (!text(input.eventSource) || !/^[a-z][a-z0-9+.-]*:\S+$/i.test(input.eventSource))) {
    return problem(`Facility ${site} eventSource must be an absolute URI`)
  }
  if (input.timeZone !== undefined) {
    try {
      if (!text(input.timeZone) || /^[+-]/.test(input.timeZone)) throw new RangeError()
      new Intl.DateTimeFormat('en-US', { timeZone: input.timeZone })
    } catch {
      return problem(`Facility ${site} must use an IANA time zone name`)
    }
  }
  if (!object(master) || !object(master.facility) || master.facility.id !== site ||
    !position(master.facility.size) || !text(master.facility.name) || !Array.isArray(master.facility.zones) ||
    !object(master.locations) || !Object.keys(master.locations).length) {
    return problem(`Facility ${site} must contain matching master data and a location map`)
  }
  if (!object(meta) || !object(meta.layout) || !text(meta.layoutHash) ||
    !Number.isSafeInteger(meta.windowStart) || !Number.isSafeInteger(meta.windowEnd) ||
    !Number.isSafeInteger(meta.focusStart) || !Number.isSafeInteger(meta.focusEnd) ||
    Number(meta.windowEnd) <= Number(meta.windowStart) || Number(meta.focusStart) < Number(meta.windowStart) ||
    Number(meta.focusEnd) > Number(meta.windowEnd) || Number(meta.focusStart) > Number(meta.focusEnd) ||
    !nonnegative(meta.tickMs) || meta.tickMs === 0 || !text(meta.generatedAt) ||
    !text(meta.version) || meta.facilityId !== site || !object(meta.params) ||
    !object(meta.params.speeds) || !object(meta.params.mast) ||
    !['gzip', 'identity'].includes(String(meta.encoding))) {
    return problem(`Facility ${site} must specify replay and focus windows, layout, physics, and encoding`)
  }
  for (const map of ['orders', 'loads', 'trailers', 'skus', 'inventory', 'resources']) {
    if (!object(master[map])) return problem(`Facility ${site} is missing master.${map}`)
  }
  for (const [id, location] of Object.entries(master.locations)) {
    if (!object(location) || location.id !== id || !position(location.pos) || !text(location.type) || !text(location.zone)) {
      return problem(`Facility ${site}: invalid location ${id}`)
    }
  }
  for (const [id, order] of Object.entries(master.orders as ObjectValue)) {
    if (!object(order) || !Array.isArray(order.lines) || order.lines.some(line => !object(line) || !text(line.id))) {
      return problem(`Facility ${site}: invalid order lines for ${id}`)
    }
  }
  const facility = input as unknown as FacilityDocument
  try {
    validateEpcisIdentifiers(input.epcisIdentifiers, facility.master)
  } catch (error) {
    return problem(`Facility ${site} epcisIdentifiers: ${error instanceof Error ? error.message : String(error)}`)
  }
  return facility
}

const handlingTypes: ReadonlySet<string> = new Set(HANDLING_TYPES)

export function readHandling(input: unknown): HandlingTask[] {
  if (!Array.isArray(input)) return problem('Handling data must be an array of task records')
  const ids = new Set<string>()
  return input.map((task: unknown, index) => {
    const label = object(task) && text(task.id) ? task.id : `record ${index + 1}`
    if (!object(task) || !text(task.id) || !text(task.type) || !handlingTypes.has(task.type) ||
      !['DONE', 'SHORT', 'EXCEPTION'].includes(String(task.status)) ||
      ![task.operatorId, task.fromLoc, task.toLoc, task.zone].every(text) || typeof task.sku !== 'string' ||
      ![task.qty, task.travelMs, task.handleMs].every(nonnegative) ||
      ![task.assignedTs, task.startTs, task.endTs].every(Number.isSafeInteger) ||
      Number(task.assignedTs) > Number(task.startTs) || Number(task.startTs) > Number(task.endTs) ||
      !Array.isArray(task.eventIds) || !task.eventIds.length || !task.eventIds.every(text)) {
      return problem(`Handling ${label}: invalid task fields, time window, or event IDs`)
    }
    if (ids.has(task.id)) return problem(`Handling ${label}: duplicate task ID`)
    ids.add(task.id)
    return task as unknown as HandlingTask
  })
}

export function writeEvents(
  events: readonly TwinEvent[], facility: string | Pick<FacilityDocument, 'site' | 'epcisIdentifiers'>, createdAt: number, sourceId: string,
  offsets: ReadonlyMap<string, string> = new Map(),
): EpcisEventDocument {
  if (!sourceDigest.test(sourceId)) return problem('Expected a SHA-256 source identity for EPCIS events')
  const site = typeof facility === 'string' ? facility : facility?.site
  if (!text(site)) return problem('Expected a warehouse site for EPCIS events')
  const { readPoints, epcClasses } = (typeof facility === 'string' ? undefined : facility.epcisIdentifiers) ?? {}
  return {
    '@context': [EPCIS_CONTEXT, context],
    type: 'EPCISDocument', schemaVersion: '2.0', creationDate: iso(createdAt),
    'twin:warehouseVersion': WAREHOUSE_VERSION,
    epcisBody: { eventList: events.map((event): PickObservation | WarehouseExtension => {
      const { id, ts, type, ...fields } = event
      const common: EpcisFields = {
        eventID: `${eventPrefix}${sourceId}:${fields.system}:${ts}:${encodeURIComponent(id)}`, eventTime: iso(ts),
        eventTimeZoneOffset: offsets.get(id) ?? '+00:00', 'twin:site': site,
      }
      const qty = fields.payload?.qty
      if (type === 'PICK_CONFIRM' && (!nonnegative(qty) || !Number.isSafeInteger(qty) || hasPickPayloadUnit(fields.payload))) {
        return problem(`Event ${id}: quantity must be a finite non-negative number of whole items with no unit of measure`)
      }
      if (type !== 'PICK_CONFIRM' || !text(fields.fromLoc) || !text(fields.refs.sku) || !nonnegative(qty) || qty === 0) {
        return { ...common, type: 'twin:ReplayEvent', 'twin:record': { type, ...fields } }
      }
      const { fromLoc, refs: { sku, ...refs }, payload, ...remaining } = fields
      const { qty: _qty, ...pickDetails } = payload ?? {}
      return {
        ...common, type: 'ObjectEvent', action: 'OBSERVE', bizStep: pickStep,
        readPoint: { id: mappedEpcisIdentifier(readPoints, fromLoc) ?? uri('location', fromLoc) },
        quantityList: [{ epcClass: mappedEpcisIdentifier(epcClasses, sku) ?? uri('item', sku), quantity: qty }],
        'twin:record': { ...remaining, refs, payload: pickDetails },
      }
    }) },
  }
}

function warehouseEventReader(facility: FacilityDocument, validateReplayWindow: boolean) {
  const lines = orderLineIds(facility.master.orders)
  const identifiers = {
    readPoints: indexEpcisIdentifiers(facility.epcisIdentifiers?.readPoints),
    epcClasses: indexEpcisIdentifiers(facility.epcisIdentifiers?.epcClasses),
  }
  return (entry: unknown, index = 0) => readEvent(entry, facility, lines, index, identifiers, validateReplayWindow)
}

function readEvent(
  entry: unknown, facility: FacilityDocument, lines: ReadonlySet<string>, index: number,
  identifiers: { readPoints: ReadonlyMap<string, string>; epcClasses: ReadonlyMap<string, string> },
  validateReplayWindow: boolean,
): TwinEvent {
  const label = object(entry) && text(entry.eventID) ? entry.eventID : `record ${index + 1}`
  try {
    if (!object(entry) || entry['twin:site'] !== facility.site || !text(entry.eventTime) ||
      !validSiteOffset(entry.eventTimeZoneOffset)) {
      return problem('invalid event time, time zone offset, or site')
    }
    const id = eventIdentifier(entry.eventID)
    const ts = parseEventTime(entry.eventTime)
    if (ts === undefined || !/T.*(?:Z|[+-]\d\d:\d\d)$/.test(entry.eventTime)) {
      return problem('event time must have a valid calendar date and zone offset')
    }
    if (validateReplayWindow && (ts < facility.meta.windowStart || ts > facility.meta.windowEnd)) {
      return problem('event time is outside the facility replay window')
    }
    const fields = entry['twin:record']
    if (!object(fields) || !SYSTEMS.includes(fields.system as System) || !object(fields.refs) ||
      (fields.payload !== undefined && !object(fields.payload))) return problem('invalid warehouse event details')
    const normalized = { ...fields, id, ts } as unknown as TwinEvent
    if (normalized.payload?.qty !== undefined && !nonnegative(normalized.payload.qty)) {
      return problem('quantity must be a finite non-negative number')
    }
    if (entry.type === 'ObjectEvent') {
      const quantity = Array.isArray(entry.quantityList) && entry.quantityList.length === 1 ? entry.quantityList[0] : undefined
      if (entry.action !== 'OBSERVE' || entry.bizStep !== pickStep || !object(entry.readPoint) || !object(quantity) ||
        typeof quantity.quantity !== 'number' || !Number.isSafeInteger(quantity.quantity) || quantity.quantity <= 0 ||
        hasPickUnit(quantity) || normalized.payload?.qty !== undefined ||
        fields.type !== undefined || fields.fromLoc !== undefined || normalized.refs.sku !== undefined) return problem('invalid pick observation')
      normalized.type = 'PICK_CONFIRM'
      normalized.fromLoc = pickIdentifier('location', entry.readPoint.id, identifiers.readPoints)
      normalized.refs = { ...normalized.refs, sku: pickIdentifier('item', quantity.epcClass, identifiers.epcClasses) }
      normalized.payload = { ...normalized.payload, qty: quantity.quantity }
    } else if (entry.type !== 'twin:ReplayEvent' || !text(fields.type)) {
      return problem('unsupported EPCIS event type')
    }
    if (!EVENT_TYPES.includes(normalized.type)) return problem(`unknown warehouse event type ${normalized.type}`)
    if (normalized.type === 'PICK_CONFIRM' && (!text(normalized.fromLoc) || !text(normalized.refs.sku) ||
      !nonnegative(normalized.payload?.qty) || hasPickPayloadUnit(normalized.payload) ||
      (entry.type === 'twin:ReplayEvent' && normalized.payload.qty !== 0))) {
      return problem('pick requires a location and SKU, and a positive quantity must use an EPCIS ObjectEvent')
    }
    for (const location of [normalized.fromLoc, normalized.toLoc]) {
      if (location !== undefined && (!text(location) || !Object.prototype.hasOwnProperty.call(facility.master.locations, location))) {
        return problem(`unknown location ${String(location)}`)
      }
    }
    for (const reference of unknownEventReferences(normalized.refs, facility.master, lines)) return problem(reference)
    const timelineProblem = checkTimeline(normalized.payload?.timeline, normalized.payload?.path, normalized.durMs)
    if (timelineProblem) return problem(timelineProblem)
    return normalized
  } catch (error) {
    return problem(`Event ${label}: ${error instanceof Error ? error.message : String(error)}`)
  }
}

export function createLivePickReader(facility: FacilityDocument): (entry: unknown) => Omit<LivePick, 'receivedAt'> {
  const read = warehouseEventReader(facility, false)
  return entry => {
    if (object(entry) && Object.prototype.hasOwnProperty.call(entry, 'errorDeclaration')) {
      return problem('EPCIS errorDeclaration requires reconciliation')
    }
    if (!object(entry) || entry.type !== 'ObjectEvent' || !text(entry.eventID)) {
      return problem('Live monitoring expects a positive EPCIS pick observation')
    }
    const event = read(entry)
    const quantity = event.payload?.qty
    if (event.type !== 'PICK_CONFIRM' || !event.fromLoc || !event.refs.sku || !quantity) {
      return problem('Live monitoring expects a positive EPCIS pick observation')
    }
    return {
      id: event.id,
      eventId: entry.eventID,
      location: event.fromLoc,
      sku: event.refs.sku,
      quantity,
      eventTime: event.ts,
    }
  }
}

function pickIdentifier(kind: 'location' | 'item', value: unknown, aliases: ReadonlyMap<string, string>): string {
  if (text(value) && !value.startsWith(namespace)) {
    const local = aliases.get(value)
    if (local !== undefined) return local
    return problem(`unmapped EPCIS ${kind} identifier ${value}`)
  }
  return identifier(kind, value)
}

export function readEvents(input: unknown, facility: FacilityDocument): TwinEvent[] {
  if (!object(input) || input.type !== 'EPCISDocument' || input.schemaVersion !== '2.0' ||
    input['twin:warehouseVersion'] !== WAREHOUSE_VERSION || !Array.isArray(input['@context']) ||
    !input['@context'].includes(EPCIS_CONTEXT) || !object(input.epcisBody) || !Array.isArray(input.epcisBody.eventList)) {
    return problem(`Expected an EPCIS 2.0 document using the Warehouse Twin ${WAREHOUSE_VERSION} profile`)
  }
  const ids = new Set<string>()
  const read = warehouseEventReader(facility, true)
  let previous: TwinEvent | undefined
  return input.epcisBody.eventList.map((entry, index) => {
    const event = read(entry, index)
    if (ids.has(event.id)) return problem(`Duplicate event ${event.id}`)
    if (previous && (event.ts < previous.ts || (event.ts === previous.ts && event.id < previous.id))) {
      return problem(`Event ${event.id} is out of order after ${previous.id}`)
    }
    ids.add(event.id)
    previous = event
    return event
  })
}
