import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { gzipSync } from 'node:zlib'
import { writeEvents } from '../app/src/contracts/warehouse.ts'
import { scaleFixture } from './scale-fixture.mjs'

const [, , preview] = process.argv
if (!preview || process.argv.length !== 3) {
  console.error('Usage: node verification/prepare-scale.mjs <scratch-build-directory>')
  process.exit(2)
}

const root = join(resolve(preview), 'dataset')
const original = JSON.parse(await readFile(join(root, 'facility.json'), 'utf8'))
const fixture = scaleFixture(original)
const facility = { ...original, meta: { ...fixture.meta, encoding: 'gzip' }, master: fixture.master }
const events = writeEvents(fixture.events, facility, facility.meta.windowEnd, 'd'.repeat(64))
const output = join(root, 'scale')
await mkdir(output)
await Promise.all([
  writeFile(join(output, 'facility.json'), `${JSON.stringify(facility)}\n`),
  writeFile(join(output, 'events.epcis.json.gz'), gzipSync(JSON.stringify(events))),
  writeFile(join(output, 'handling.json.gz'), gzipSync('[]')),
])
