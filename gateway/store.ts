import { createHash, randomUUID } from 'node:crypto'
import { DatabaseSync } from 'node:sqlite'
import { createLivePickReader, type LiveCursor, type LivePick, type LivePickFrame, type LiveSnapshot, type LiveSourceStatus } from '../app/src/contracts/live'
import { assertLayoutMatches } from '../app/src/contracts/validate-dataset'
import { readFacility, type FacilityDocument } from '../app/src/contracts/warehouse'

export interface LiveAccessGrant {
  token: string
  expiresAt: number
}

export interface LiveSiteConfig {
  facility: FacilityDocument
  sourceId: string
  readers: readonly LiveAccessGrant[]
  producers: readonly LiveAccessGrant[]
  staleAfterMs?: number
}

export interface LiveStoreOptions {
  databasePath: string
  sites: readonly LiveSiteConfig[]
  now?: () => number
  retentionMs?: number
  maxJournalEntries?: number
  maxEventAgeMs?: number
  maxIdentityEntries?: number
  maxFutureSkewMs?: number
  maxDatabasePages?: number
  rebaseline?: { site: string; events: unknown[]; token?: string }
}

export interface SourceProgress {
  token?: string
  previousToken?: string | null
}

export class LiveRequestError extends Error {
  constructor(readonly status: number, readonly reason: string) {
    super(reason)
  }
}

type PendingPick = Omit<LivePick, 'receivedAt'>
type IngestResult =
  | { status: 'accepted' | 'duplicate'; eventId: string; sequence: number }
  | { status: 'quarantined'; reason: string }

interface PageReceipt {
  sequence: number
  results: IngestResult[]
}

interface SiteState {
  site: string
  epoch: string
  revision: string
  source_id: string
  head: number
  floor: number
  head_time: number
  floor_time: number
  checked_at: number | null
  progress_token: string | null
  last_page: string | null
  last_results: string | null
  reason: string | null
  identity_count: number
}

interface PickRow {
  id: string
  event_id: string
  location: string
  sku: string
  quantity: number
  event_time: number
  received_at: number
}

interface JournalRow extends PickRow {
  sequence: number
}

const pickColumns = 'site, id, event_id, location, sku, quantity, event_time, received_at, id_key'
const replaceProjection = (table: 'latest' | 'checkpoint') => `
  ON CONFLICT (site, location) DO UPDATE SET id = excluded.id, event_id = excluded.event_id,
    sku = excluded.sku, quantity = excluded.quantity, event_time = excluded.event_time,
    received_at = excluded.received_at, id_key = excluded.id_key
  WHERE excluded.event_time > ${table}.event_time
    OR (excluded.event_time = ${table}.event_time AND excluded.id_key > ${table}.id_key)
`

const schema = `
  CREATE TABLE IF NOT EXISTS sites (
    site TEXT PRIMARY KEY, epoch TEXT NOT NULL, revision TEXT NOT NULL, source_id TEXT NOT NULL,
    head INTEGER NOT NULL, floor INTEGER NOT NULL, head_time INTEGER NOT NULL, floor_time INTEGER NOT NULL,
    checked_at INTEGER, progress_token TEXT, last_page TEXT, last_results TEXT, reason TEXT, identity_count INTEGER NOT NULL
  ) STRICT;
  CREATE TABLE IF NOT EXISTS journal (
    site TEXT NOT NULL, sequence INTEGER NOT NULL, id TEXT NOT NULL, event_id TEXT NOT NULL,
    location TEXT NOT NULL, sku TEXT NOT NULL, quantity INTEGER NOT NULL, event_time INTEGER NOT NULL,
    received_at INTEGER NOT NULL, id_key BLOB NOT NULL, PRIMARY KEY (site, sequence)
  ) STRICT;
  CREATE INDEX IF NOT EXISTS journal_time ON journal(site, received_at);
  CREATE TABLE IF NOT EXISTS identities (
    site TEXT NOT NULL, id TEXT NOT NULL, event_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    PRIMARY KEY (site, id), UNIQUE (site, event_id)
  ) STRICT;
  CREATE TABLE IF NOT EXISTS quarantine (
    row INTEGER PRIMARY KEY, site TEXT NOT NULL, received_at INTEGER NOT NULL, reason TEXT NOT NULL
  ) STRICT;
  CREATE INDEX IF NOT EXISTS quarantine_site ON quarantine(site, row);
  CREATE TABLE IF NOT EXISTS latest (
    site TEXT NOT NULL, id TEXT NOT NULL, event_id TEXT NOT NULL, location TEXT NOT NULL, sku TEXT NOT NULL,
    quantity INTEGER NOT NULL, event_time INTEGER NOT NULL, received_at INTEGER NOT NULL, id_key BLOB NOT NULL,
    PRIMARY KEY (site, location)
  ) STRICT;
  CREATE TABLE IF NOT EXISTS checkpoint (
    site TEXT NOT NULL, id TEXT NOT NULL, event_id TEXT NOT NULL, location TEXT NOT NULL, sku TEXT NOT NULL,
    quantity INTEGER NOT NULL, event_time INTEGER NOT NULL, received_at INTEGER NOT NULL, id_key BLOB NOT NULL,
    PRIMARY KEY (site, location)
  ) STRICT;
`

function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(',')}]`
  if (value === null || typeof value !== 'object') return JSON.stringify(value)
  const entries = Object.entries(value).filter(([, item]) => item !== undefined)
  entries.sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)
  return `{${entries.map(([key, item]) => `${JSON.stringify(key)}:${stableJson(item)}`).join(',')}}`
}

function digest(value: unknown): string {
  return createHash('sha256').update(stableJson(value)).digest('hex')
}

function positive(value: number, label: string): number {
  if (!Number.isSafeInteger(value) || value < 1) throw new Error(`Invalid ${label}`)
  return value
}

function pickOf(row: PickRow): LivePick {
  return {
    id: row.id, eventId: row.event_id, location: row.location, sku: row.sku,
    quantity: row.quantity, eventTime: row.event_time, receivedAt: row.received_at,
  }
}

function publicFacility({ master, meta, site, units, version, timeZone, eventSource }: FacilityDocument): FacilityDocument {
  return {
    site, units, version, timeZone, eventSource,
    meta: {
      windowStart: meta.windowStart, windowEnd: meta.windowEnd, focusStart: meta.focusStart,
      focusEnd: meta.focusEnd, version: meta.version, facilityId: meta.facilityId, tickMs: meta.tickMs,
      params: meta.params, generatedAt: meta.generatedAt, encoding: meta.encoding,
      layout: meta.layout, layoutHash: meta.layoutHash, grounding: meta.grounding,
      counts: {
        events: 0, orders: 0, orderLines: 0, handlingTasks: 0,
        skus: Object.keys(master.skus).length, locations: Object.keys(master.locations).length,
      },
    },
    master: {
      facility: master.facility, locations: master.locations, skus: master.skus,
      resources: {}, inventory: {}, orders: {}, loads: {}, trailers: {}, carriers: {},
    },
  }
}

interface SiteDefinition {
  config: LiveSiteConfig
  facility: FacilityDocument
  readPick: (record: unknown) => PendingPick
  revision: string
  staleAfterMs: number
}

export class LiveStore {
  private readonly db: DatabaseSync
  private readonly sites = new Map<string, SiteDefinition>()
  private readonly unavailable = new Map<string, string>()
  private readonly retentionMs: number
  private readonly maxJournalEntries: number
  private readonly maxEventAgeMs: number
  private readonly maxIdentityEntries: number
  private readonly maxFutureSkewMs: number
  private readonly statements = new Map<string, ReturnType<DatabaseSync['prepare']>>()
  private readonly lastCompactedAt = new Map<string, number>()
  readonly now: () => number

  constructor(options: LiveStoreOptions) {
    this.now = options.now ?? Date.now
    this.retentionMs = positive(options.retentionMs ?? 30 * 60 * 1000, 'rewind duration')
    this.maxJournalEntries = positive(options.maxJournalEntries ?? 100_000, 'journal limit')
    this.maxEventAgeMs = positive(options.maxEventAgeMs ?? 24 * 60 * 60 * 1000, 'maximum event age')
    this.maxIdentityEntries = positive(options.maxIdentityEntries ?? 1_000_000, 'identity limit')
    this.maxFutureSkewMs = positive(options.maxFutureSkewMs ?? 5 * 60 * 1000, 'future skew')
    if (options.sites.length === 0) throw new Error('Configure at least one live site')
    const tokens = new Set<string>()
    for (const config of options.sites) {
      const facility = readFacility(config.facility)
      if (this.sites.has(facility.site) || !config.sourceId.trim() || config.sourceId.length > 256) {
        throw new Error('Each live site requires a unique ID and a source ID of at most 256 characters')
      }
      assertLayoutMatches(facility.meta)
      if (config.readers.length === 0 || config.producers.length === 0) {
        throw new Error('Each live site requires a reader and a producer grant')
      }
      for (const grant of [...config.readers, ...config.producers]) {
        if (!/^[A-Za-z0-9._~+/-]{16,256}$/.test(grant.token) || tokens.has(grant.token)) {
          throw new Error('Live grants require distinct bearer tokens between 16 and 256 characters')
        }
        positive(grant.expiresAt, 'grant expiry')
        tokens.add(grant.token)
      }
      this.sites.set(facility.site, {
        config, facility: publicFacility(facility), readPick: createLivePickReader(facility),
        revision: digest(facility), staleAfterMs: positive(config.staleAfterMs ?? 15_000, 'freshness threshold'),
      })
    }
    if (options.rebaseline && !this.sites.has(options.rebaseline.site)) throw new Error('Unknown rebaseline site')
    const maxPages = positive(options.maxDatabasePages ?? 131_072, 'database page limit')
    this.db = new DatabaseSync(options.databasePath)
    try {
      this.db.exec(`PRAGMA busy_timeout = 2000; PRAGMA journal_mode = WAL; PRAGMA synchronous = FULL;
        PRAGMA max_page_count = ${maxPages}; PRAGMA journal_size_limit = 4194304;`)
      this.db.exec(schema)
      this.transaction(() => {
        for (const [site, definition] of this.sites) {
          const state = this.statement('SELECT * FROM sites WHERE site = ?').get(site) as unknown as SiteState | undefined
          if (options.rebaseline?.site === site) {
            if (state) this.removeSiteData(site)
            this.initialize(site, definition)
            const results = this.append(site, options.rebaseline.events, {
              token: options.rebaseline.token, previousToken: null,
            }, 'baseline')
            if (results.results.some(({ status }) => status !== 'accepted')) {
              throw new Error('Rebaseline must contain unique, valid observations')
            }
          } else if (!state) {
            this.initialize(site, definition)
          } else if (state.revision !== definition.revision || state.source_id !== definition.config.sourceId) {
            throw new Error('A facility or source change requires a reconciled live rebaseline')
          }
        }
      })
    } catch (error) {
      this.db.close()
      throw error
    }
  }

  private statement(sql: string): ReturnType<DatabaseSync['prepare']> {
    const cached = this.statements.get(sql)
    if (cached) return cached
    const statement = this.db.prepare(sql)
    this.statements.set(sql, statement)
    return statement
  }

  private transaction<T>(operation: () => T): T {
    this.db.exec('BEGIN IMMEDIATE')
    try {
      const result = operation()
      this.db.exec('COMMIT')
      return result
    } catch (error) {
      try { this.db.exec('ROLLBACK') } catch { /* SQLite may roll back failed writes itself. */ }
      throw error
    }
  }

  private initialize(site: string, definition: SiteDefinition) {
    const now = this.now()
    this.statement('INSERT INTO sites VALUES (?, ?, ?, ?, 0, 0, ?, ?, NULL, NULL, NULL, NULL, NULL, 0)')
      .run(site, randomUUID(), definition.revision, definition.config.sourceId, now, now)
  }

  private removeSiteData(site: string) {
    for (const table of ['journal', 'identities', 'latest', 'checkpoint', 'quarantine', 'sites']) {
      this.statement(`DELETE FROM ${table} WHERE site = ?`).run(site)
    }
  }

  private state(site: string): SiteState {
    return this.statement('SELECT * FROM sites WHERE site = ?').get(site) as unknown as SiteState
  }

  private cursor(state: SiteState, sequence: number): LiveCursor {
    return { site: state.site, epoch: state.epoch, revision: state.revision, sequence }
  }

  private source(state: SiteState): LiveSourceStatus {
    const capacity = state.identity_count >= this.maxIdentityEntries ? 'identity-capacity' : null
    const reason = this.unavailable.get(state.site) ?? state.reason ?? capacity
    return {
      sourceId: state.source_id, checkedAt: state.checked_at,
      staleAfterMs: this.sites.get(state.site)!.staleAfterMs, incomplete: reason !== null, reason,
    }
  }

  grants(site: string, role: 'reader' | 'producer'): readonly LiveAccessGrant[] {
    const config = this.sites.get(site)?.config
    return (role === 'reader' ? config?.readers : config?.producers) ?? []
  }

  facility(site: string) {
    const definition = this.sites.get(site)!
    return { version: 1, site, revision: definition.revision, facility: definition.facility }
  }

  progress(site: string) {
    const state = this.state(site)
    return { progressToken: state.progress_token, cursor: this.cursor(state, state.head) }
  }

  private checkCursor(state: SiteState, cursor: LiveCursor) {
    if (cursor.site !== state.site || cursor.epoch !== state.epoch || cursor.revision !== state.revision) {
      throw new LiveRequestError(409, 'stream-reset')
    }
    if (cursor.sequence < state.floor) throw new LiveRequestError(410, 'cursor-expired')
    if (cursor.sequence > state.head) throw new LiveRequestError(409, 'cursor-ahead')
  }

  private frame(state: SiteState, row: JournalRow): LivePickFrame {
    return {
      type: 'pick', cursor: this.cursor(state, row.sequence), previous: this.cursor(state, row.sequence - 1),
      pick: pickOf(row),
    }
  }

  private compact(site: string, now: number) {
    try {
      this.transaction(() => this.trim(this.state(site), now))
    } catch {
      this.unavailable.set(site, 'storage-unavailable')
    }
  }

  maintain(site: string) {
    const now = this.now()
    const previous = this.lastCompactedAt.get(site)
    if (previous === undefined || now < previous || now - previous >= 1000) {
      this.compact(site, now)
      this.lastCompactedAt.set(site, now)
    }
  }

  snapshot(site: string, cursor?: LiveCursor): LiveSnapshot {
    this.compact(site, this.now())
    const state = this.state(site)
    if (cursor) this.checkCursor(state, cursor)
    const sequence = cursor?.sequence ?? state.head
    const rows = sequence === state.head
      ? this.statement('SELECT * FROM latest WHERE site = ? ORDER BY location').all(site)
      : this.statement(`
        SELECT * FROM (
          SELECT *, row_number() OVER (PARTITION BY location ORDER BY event_time DESC, id_key DESC) AS rank
          FROM (
            SELECT ${pickColumns} FROM checkpoint WHERE site = ?
            UNION ALL SELECT ${pickColumns} FROM journal WHERE site = ? AND sequence <= ?
          )
        ) WHERE rank = 1 ORDER BY location
      `).all(site, site, sequence)
    const time = sequence === state.floor ? state.floor_time :
      (this.statement('SELECT received_at FROM journal WHERE site = ? AND sequence = ?')
        .get(site, sequence) as { received_at: number }).received_at
    const result = {
      version: 1 as const, projectionVersion: 1 as const,
      cursor: this.cursor(state, sequence), floor: this.cursor(state, state.floor),
      source: this.source(state), picks: (rows as unknown as PickRow[]).map(pickOf), receivedAt: time,
    }
    return result
  }

  history(site: string, before: LiveCursor | undefined, limit: number, at?: LiveCursor) {
    this.compact(site, this.now())
    const state = this.state(site)
    if (before) this.checkCursor(state, before)
    if (at) this.checkCursor(state, at)
    const cut = at?.sequence ?? state.head
    const rows = this.statement('SELECT * FROM journal WHERE site = ? AND sequence < ? ORDER BY sequence DESC LIMIT ?')
      .all(site, Math.min(before?.sequence ?? cut + 1, cut + 1), limit) as unknown as JournalRow[]
    return {
      version: 1, cursor: this.cursor(state, cut), floor: this.cursor(state, state.floor),
      events: rows.reverse().map((row) => this.frame(state, row)),
    }
  }

  tail(site: string, after: LiveCursor, limit: number) {
    const state = this.state(site)
    this.checkCursor(state, after)
    const rows = this.statement('SELECT * FROM journal WHERE site = ? AND sequence > ? ORDER BY sequence LIMIT ?')
      .all(site, after.sequence, limit) as unknown as JournalRow[]
    return { events: rows.map((row) => this.frame(state, row)), head: state.head, source: this.source(state) }
  }

  ingest(site: string, records: unknown[], progress?: SourceProgress) {
    try {
      const receipt = this.transaction(() => this.append(site, records, progress))
      this.unavailable.delete(site)
      return receipt
    } catch (error) {
      if (error instanceof LiveRequestError && error.status === 503) this.unavailable.set(site, error.reason)
      else if (!(error instanceof LiveRequestError)) this.unavailable.set(site, 'storage-unavailable')
      if (error instanceof LiveRequestError) throw error
      throw new LiveRequestError(503, 'storage-unavailable')
    }
  }

  private prepareRecord(definition: SiteDefinition, record: unknown): PendingPick | { reason: string } {
    if (record && typeof record === 'object' && Object.hasOwn(record, 'errorDeclaration')) {
      return { reason: 'unsupported-correction' }
    }
    try {
      const pick = definition.readPick(record)
      if ([pick.id, pick.eventId, pick.location, pick.sku].some(value => value.length > 512 || value.includes('\0'))) {
        return { reason: 'invalid-pick' }
      }
      return pick
    } catch {
      return { reason: 'invalid-pick' }
    }
  }

  private append(site: string, records: unknown[], progress?: SourceProgress, mode: 'receipt' | 'baseline' = 'receipt') {
    const siteDefinition = this.sites.get(site)!
    const state = this.state(site)
    const now = Math.max(this.now(), state.head_time)
    const prepared = records.map(record => this.prepareRecord(siteDefinition, record))
    const page = progress?.token === undefined ? null : digest(prepared)
    if (page !== null && progress?.token === state.progress_token) {
      if (page !== state.last_page || !state.last_results) throw new LiveRequestError(409, 'source-progress-conflict')
      const saved = JSON.parse(state.last_results) as PageReceipt | IngestResult[]
      const results = Array.isArray(saved) ? saved : saved.results
      // Earlier preview databases only stored the dispositions. Their last accepted row, if any,
      // records the original page head. An ambiguous retry must fetch the durable progress token.
      const sequence = Array.isArray(saved) ? results.reduce((head, result) =>
        result.status === 'accepted' ? Math.max(head, result.sequence) : head, 0) : saved.sequence
      if (Array.isArray(saved) && sequence === 0) throw new LiveRequestError(409, 'source-progress-conflict')
      return { version: 1, cursor: this.cursor(state, sequence), results, progressToken: state.progress_token }
    }
    if (page !== null && progress?.previousToken !== state.progress_token) {
      throw new LiveRequestError(409, 'source-progress-conflict')
    }
    const results: IngestResult[] = []
    const quarantine = (reason: string) => {
      this.statement('INSERT INTO quarantine(site, received_at, reason) VALUES (?, ?, ?)').run(site, now, reason)
      state.reason ??= reason
      results.push({ status: 'quarantined', reason })
    }

    for (const pick of prepared) {
      if ('reason' in pick) {
        quarantine(pick.reason)
        continue
      }
      const fingerprint = digest(pick)
      const identities = this.statement(`SELECT event_id, fingerprint, sequence FROM identities
        WHERE site = ? AND id = ? UNION SELECT event_id, fingerprint, sequence FROM identities
        WHERE site = ? AND event_id = ?`).all(site, pick.id, site, pick.eventId) as {
          event_id: string; fingerprint: string; sequence: number
        }[]
      if (identities.length > 0) {
        const prior = identities[0]
        if (identities.length === 1 && prior.event_id === pick.eventId && prior.fingerprint === fingerprint) {
          results.push({ status: 'duplicate', eventId: pick.eventId, sequence: Number(prior.sequence) })
        } else {
          quarantine('identity-conflict')
        }
        continue
      }
      if (pick.eventTime > now + this.maxFutureSkewMs || (mode === 'receipt' && pick.eventTime < now - this.maxEventAgeMs)) {
        quarantine('event-time-outside-acceptance-window')
        continue
      }
      if (state.identity_count >= this.maxIdentityEntries) throw new LiveRequestError(503, 'identity-capacity')
      state.identity_count += 1
      state.head += 1
      state.head_time = now
      const idKey = Buffer.from(pick.id, 'utf16le').swap16()
      const row = [site, pick.id, pick.eventId, pick.location, pick.sku, pick.quantity, pick.eventTime, now, idKey]
      this.statement(`INSERT INTO journal (${pickColumns}, sequence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`)
        .run(...row, state.head)
      this.statement(`INSERT INTO latest (${pickColumns}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ${replaceProjection('latest')}`)
        .run(...row)
      this.statement('INSERT INTO identities VALUES (?, ?, ?, ?, ?)')
        .run(site, pick.id, pick.eventId, fingerprint, state.head)
      results.push({ status: 'accepted', eventId: pick.eventId, sequence: state.head })
    }

    if (progress) {
      state.checked_at = Math.max(now, state.checked_at ?? now)
      state.progress_token = progress.token ?? state.progress_token
      if (page !== null) {
        state.last_page = page
        state.last_results = JSON.stringify({ sequence: state.head, results } satisfies PageReceipt)
      }
    }
    this.statement(`UPDATE sites SET head = ?, head_time = ?, checked_at = ?, progress_token = ?, last_page = ?,
      last_results = ?, reason = ?, identity_count = ? WHERE site = ?`)
      .run(state.head, state.head_time, state.checked_at, state.progress_token, state.last_page, state.last_results,
        state.reason, state.identity_count, site)
    this.statement(`DELETE FROM quarantine WHERE site = ? AND row <= (
      SELECT row FROM quarantine WHERE site = ? ORDER BY row DESC LIMIT 1 OFFSET 1000
    )`).run(site, site)
    this.trim(state, now)
    return { version: 1, cursor: this.cursor(state, state.head), results, progressToken: state.progress_token }
  }

  private trim(state: SiteState, now: number) {
    const expired = (this.statement('SELECT max(sequence) AS sequence FROM journal WHERE site = ? AND received_at < ?')
      .get(state.site, now - this.retentionMs) as { sequence: number | null }).sequence
    const floor = Math.max(state.head - this.maxJournalEntries, state.floor, Number(expired ?? 0))
    if (floor <= state.floor) return
    const receivedAt = (this.statement('SELECT received_at FROM journal WHERE site = ? AND sequence = ?')
      .get(state.site, floor) as { received_at: number }).received_at
    this.statement(`INSERT INTO checkpoint (${pickColumns})
      SELECT ${pickColumns} FROM journal WHERE site = ? AND sequence <= ? ${replaceProjection('checkpoint')}`)
      .run(state.site, floor)
    this.statement('DELETE FROM journal WHERE site = ? AND sequence <= ?').run(state.site, floor)
    this.statement('UPDATE sites SET floor = ?, floor_time = ? WHERE site = ?').run(floor, receivedAt, state.site)
  }

  metrics(site: string) {
    this.compact(site, this.now())
    const state = this.state(site)
    return {
      head: state.head, floor: state.floor, retainedEvents: state.head - state.floor, retainedIdentities: state.identity_count,
      retentionMs: this.retentionMs, maxJournalEntries: this.maxJournalEntries, maxIdentityEntries: this.maxIdentityEntries,
    }
  }

  close() {
    this.db.close()
  }
}
