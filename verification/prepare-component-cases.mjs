import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { gunzipSync } from 'node:zlib'
import { conveyorFixture, fixtureDocument } from './component-fixture.mjs'
import { sorterFixture } from './sorter-fixture.mjs'
import { shuttleFixture } from './shuttle-fixture.mjs'

const [, , build] = process.argv
if (!build || process.argv.length !== 3) {
  console.error('Usage: node verification/prepare-component-cases.mjs <local-build-directory>')
  process.exit(2)
}

const root = join(resolve(build), 'dataset')
const decode = async (dir, name) => JSON.parse(gunzipSync(await readFile(join(dir, `${name}.json.gz`))).toString('utf8'))
const localId = (event) => decodeURIComponent(event.eventID.split(':').at(-1))
const order = (a, b) => Date.parse(a.eventTime) - Date.parse(b.eventTime) ||
  (localId(a) < localId(b) ? -1 : localId(a) > localId(b) ? 1 : 0)

for (const [source, destination, compose] of [
  ['', 'conveyor-only', conveyorFixture],
  ['amr', 'conveyor-mixed', conveyorFixture],
  ['', 'sorter-pack', facility => sorterFixture(facility, 'pack')],
  ['', 'sorter-conveyor', facility => sorterFixture(facility, 'conveyor')],
  ['', 'shuttle-standalone', facility => shuttleFixture(facility, 'standalone')],
  ['', 'shuttle-conveyor', facility => shuttleFixture(facility, 'conveyor')],
]) {
  const directory = join(root, source)
  const facility = JSON.parse(await readFile(join(directory, 'facility.json'), 'utf8'))
  const original = await decode(directory, 'events.epcis')
  const handling = await decode(directory, 'handling')
  const fixture = compose(facility)
  handling.push(...(fixture.handling ?? []))
  const observations = fixtureDocument(fixture.facility, fixture.events)
  original.epcisBody.eventList.push(...observations.epcisBody.eventList)
  original.epcisBody.eventList.sort(order)
  fixture.facility.meta.counts.events = original.epcisBody.eventList.length
  fixture.facility.meta.counts.handlingTasks = handling.length
  const out = join(root, destination)
  await mkdir(out)
  for (const [file, contents] of [['facility', fixture.facility], ['events.epcis', original], ['handling', handling]]) {
    await writeFile(join(out, `${file}.json`), `${JSON.stringify(contents)}\n`)
  }
}
