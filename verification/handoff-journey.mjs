import { unzipSync, zipSync } from 'fflate'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'
import { readEvents, readFacility } from '../app/src/contracts/warehouse.ts'
const [, , url, root] = process.argv
if (!url || !root) throw Error('Supply a preview URL and new evidence directory')
const run = (script, ...args) => execFileSync(process.execPath, [script, ...args], { stdio: 'inherit' })
run('verification/owner-handoff.mjs', url, root)
const zip = resolve(root, 'warehouse-agent-handoff.zip')
const mapping = JSON.parse(readFileSync('verification/fixtures/annex-mapping.json', 'utf8'))
const reviewed = resolve(root, 'reviewed.json')
const dir = resolve(root, 'bundle')
const attempt = (config, reason) => {
  writeFileSync(reviewed, JSON.stringify(config))
  assert.throws(
    () => execFileSync(process.execPath, ['scripts/build-handoff.mjs', zip, reviewed, dir], { stdio: 'pipe' }),
    reason,
  )
}
attempt(mapping, /Review these files first/)
mapping.archiveSha256 = createHash('sha256').update(readFileSync(zip)).digest('hex')
attempt({ ...mapping, scope: '' }, /Confirm scope/)
attempt({ ...mapping, plan: { ...mapping.plan, widthM: 41 } }, /Scale mismatch/)
const partial = structuredClone(mapping)
delete partial.plan.racksPx['J-12']
attempt(partial, /Unmatched bin J-12/)
const bad = unzipSync(readFileSync(zip))
const input = Object.keys(bad).find((name) => name.endsWith('.csv'))
bad[input] = Buffer.from(Buffer.from(bad[input]).toString().replace('BLUE,2,18', 'BLUE,1000,18'))
const manifest = JSON.parse(Buffer.from(bad['manifest.json']))
manifest.files.find(file => file.path === input).bytes = bad[input].length
bad['manifest.json'] = Buffer.from(JSON.stringify(manifest))
const invalid = resolve(root, 'overdraw.zip')
writeFileSync(invalid, zipSync(bad))
writeFileSync(
  reviewed,
  JSON.stringify({ ...mapping, archiveSha256: createHash('sha256').update(readFileSync(invalid)).digest('hex') }),
)
assert.throws(
  () => execFileSync(process.execPath, ['scripts/build-handoff.mjs', invalid, reviewed, dir], { stdio: 'pipe' }),
  /Stock unconfirmed.*982 units.*T-1/,
)
writeFileSync(reviewed, JSON.stringify(mapping, null, 2))
run('scripts/build-handoff.mjs', zip, reviewed, dir)
run('scripts/verify-replay-bundle.mjs', dir)
const json = (name) => JSON.parse(readFileSync(resolve(dir, name), 'utf8'))
const facility = readFacility(json('facility.json'))
const events = readEvents(json('events.epcis.json'), facility)
assert.equal(facility.site, 'OSPREY')
assert.equal(facility.name, 'Small picking warehouse')
assert.equal(json('coverage.json').dimensionReview.filter((w) => w.includes('8 inferred sections')).length, 4)
assert.deepEqual(facility.master.facility.size, [40, 6, 24])
assert.deepEqual(facility.master.locations['Exit D'].pos, [20, 0, 0])
assert.deepEqual(facility.master.resources, {})
assert.deepEqual(json('handling.json'), [])
assert.equal(events.length, 4)
const expected = [
  ['B-07', 10, 16.5, 'BLUE', 18, 2],
  ['B-08', 10, 8.5, 'BLUE', 16, 1],
  ['J-11', 30, 16.5, 'RED', 17, 4],
  ['J-12', 30, 8.5, 'RED', 15, 3],
]
for (const [i, [id, x, z, sku, stock, qty]] of expected.entries()) {
  const event = events[i]
  assert.deepEqual(
    [event.id, event.type, event.ts, event.fromLoc, event.refs.sku, event.payload.qty, event.actorId],
    ['T-' + (i + 1), 'PICK_CONFIRM', Date.UTC(2026, 10, 3, 13, i + 1), id, sku, qty, undefined],
  )
  assert.deepEqual(facility.master.locations[id].pos, [40 - x, 0, z])
  assert.equal(facility.master.inventory[id + '|' + sku], stock)
  assert.equal(json('coverage.json').closing[id + '|' + sku], stock - qty)
}
run('verification/reopen-handoff.mjs', url, root)
