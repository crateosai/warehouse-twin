import { parseArgs } from 'node:util'
import { setTimeout as sleep } from 'node:timers/promises'
import { fixturePickFaces, loadLiveFixtureFacility, syntheticPick } from './live-fixture.mjs'
import { gatewayJson, liveUrl, sendPicks } from './live-http.mjs'

const { positionals: [target, facilityPath], positionals, values } = parseArgs({
  allowPositionals: true,
  options: {
    events: { type: 'string', default: '100' },
    rate: { type: 'string', default: '10' },
    faces: { type: 'string', default: '100' },
    'run-id': { type: 'string' },
    start: { type: 'string' },
    resume: { type: 'boolean', default: false },
  },
})
if (positionals.length !== 2) {
  console.error('Usage: node verification/feed-live.mjs <gateway-url> <facility.json> [--events 100] [--rate 10] [--faces 100] [--run-id <id> --start <ISO time> --resume]')
  process.exit(2)
}
const token = process.env.TWIN_LIVE_PRODUCER_TOKEN
if (!token) throw new Error('Set TWIN_LIVE_PRODUCER_TOKEN in your environment')
const start = values.start ? Date.parse(values.start) : Date.now()
const runId = values['run-id'] ?? `demo-${start}`
const count = Number(values.events)
const rate = Number(values.rate)
if (!Number.isSafeInteger(count) || count < 1 || !Number.isSafeInteger(rate) || rate < 1 || rate > 250 ||
  !Number.isSafeInteger(start) || !/^[a-zA-Z0-9_-]{1,48}$/.test(runId)) {
  throw new Error('Provide a valid run ID, start time, and positive event count. Rate must be between 1 and 250 events/s.')
}
if (values.resume && (!values['run-id'] || !values.start)) throw new Error('Resume requires the original --run-id and --start')
const facility = await loadLiveFixtureFacility(facilityPath)
const faces = fixturePickFaces(facility, Number(values.faces))
const { endpoint } = liveUrl(target, facility.site)
const progressPrefix = `fixture-v1:${runId}:${start}:${rate}:${faces.length}:`

let committed = 0
let { progressToken: previousToken } = await gatewayJson(endpoint, 'progress', token)
if (values.resume) {
  if (typeof previousToken !== 'string' || !previousToken.startsWith(progressPrefix)) {
    throw new Error('The gateway has no durable progress for this fixture run and schedule')
  }
  committed = Number(previousToken.slice(progressPrefix.length))
  if (!Number.isSafeInteger(committed) || committed < 0 || committed > count) {
    throw new Error('The durable progress is outside the requested event count')
  }
} else if (previousToken?.startsWith(progressPrefix)) {
  throw new Error('Use --resume to continue the existing fixture run')
}
console.log(JSON.stringify({ site: facility.site, runId, start: new Date(start).toISOString(), count, rate, faces: faces.length, resumeAfter: committed }))

let duplicates = 0
for (let index = committed + 1; index <= count; index++) {
  const eventTime = start + Math.floor((index - 1) * 1_000 / rate)
  const remaining = eventTime - Date.now()
  if (remaining > 0) await sleep(remaining)
  const event = syntheticPick(facility, faces[(index - 1) % faces.length], { runId, index, eventTime })
  const nextToken = `${progressPrefix}${index}`
  const result = await sendPicks(endpoint, token, [event], { token: nextToken, previousToken })
  const status = result.results[0].status
  if (status !== 'accepted' && status !== 'duplicate') throw new Error(`Gateway quarantined fixture observation ${index}`)
  if (result.progressToken !== nextToken) throw new Error('Gateway did not commit fixture progress')
  if (status === 'duplicate') duplicates++
  previousToken = nextToken
}
console.log(JSON.stringify({ committed: count, sent: count - committed, duplicates }))
