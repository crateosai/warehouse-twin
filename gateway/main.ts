import { mkdirSync, readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { readFacility } from '../app/src/contracts/warehouse'
import { createLiveGateway } from './server'

function required(name: string): string {
  const value = process.env[name]
  if (!value) throw new Error(`Set ${name}`)
  return value
}

function number(name: string, fallback: number, min = 1, max = Number.MAX_SAFE_INTEGER): number {
  const result = process.env[name] ? Number(process.env[name]) : fallback
  if (!Number.isSafeInteger(result) || result < min || result > max) throw new Error(`Invalid ${name}`)
  return result
}

function json(path: string): unknown {
  try {
    return JSON.parse(readFileSync(path, 'utf8'))
  } catch {
    throw new Error('Could not read a configured JSON input')
  }
}

function readBaseline(site: string, path: string) {
  const baseline = json(path)
  if (!baseline || typeof baseline !== 'object' || !('events' in baseline) || !Array.isArray(baseline.events)) {
    throw new Error('Rebaseline requires an events array')
  }
  const token = 'token' in baseline ? baseline.token : undefined
  if (token !== undefined && (typeof token !== 'string' || !token || token.length > 2048)) {
    throw new Error('Invalid rebaseline source token')
  }
  return { site, events: baseline.events as unknown[], token }
}

function start() {
  const facilityFile = required('TWIN_LIVE_FACILITY')
  const facilityInput = json(facilityFile)
  let facility: ReturnType<typeof readFacility>
  try {
    facility = readFacility(facilityInput)
  } catch {
    throw new Error('Configured facility does not satisfy the warehouse contract')
  }
  const databasePath = resolve(required('TWIN_LIVE_STATE'))
  const expiresAt = Date.now() + number('TWIN_LIVE_TOKEN_TTL_MS', 24 * 60 * 60_000)
  const baselineFile = process.env.TWIN_LIVE_REBASELINE
  const rebaseline = baselineFile ? readBaseline(facility.site, baselineFile) : undefined
  const port = number('TWIN_LIVE_PORT', 8787, 0, 65535)
  mkdirSync(dirname(databasePath), { recursive: true, mode: 0o700 })
  const gateway = createLiveGateway({
    databasePath,
    staticDirectory: process.env.TWIN_LIVE_STATIC,
    retentionMs: number('TWIN_LIVE_RETENTION_MS', 30 * 60_000),
    maxEventAgeMs: number('TWIN_LIVE_MAX_EVENT_AGE_MS', 24 * 60 * 60_000),
    maxIdentityEntries: number('TWIN_LIVE_MAX_IDENTITIES', 1_000_000),
    sites: [{
      facility,
      sourceId: required('TWIN_LIVE_SOURCE_ID'),
      staleAfterMs: number('TWIN_LIVE_STALE_AFTER_MS', 15_000),
      readers: [{ token: required('TWIN_LIVE_READER_TOKEN'), expiresAt }],
      producers: [{ token: required('TWIN_LIVE_PRODUCER_TOKEN'), expiresAt }],
    }],
    rebaseline,
  })
  if (rebaseline) {
    void gateway.close().then(() => process.stdout.write('Live baseline committed. Restart without TWIN_LIVE_REBASELINE.\n'))
    return
  }
  const close = () => { void gateway.close().catch(() => { process.exitCode = 1 }) }
  process.once('SIGINT', close)
  process.once('SIGTERM', close)
  gateway.server.once('error', () => {
    process.stderr.write('Could not open the live gateway listener.\n')
    process.exitCode = 1
    close()
  })
  gateway.server.listen(port, '127.0.0.1', () => {
    const address = gateway.server.address()
    if (address && typeof address === 'object') process.stdout.write(`Twin live gateway http://127.0.0.1:${address.port}\n`)
  })
}

try {
  process.umask(0o077)
  start()
} catch (error) {
  const message = error instanceof Error ? error.message : 'Unknown startup error'
  process.stderr.write(`Twin live startup failed. ${message}\n`)
  process.exitCode = 1
}
