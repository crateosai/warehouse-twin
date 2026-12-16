import { dimensionReview } from '../app/src/contracts/dimensions.ts'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { readAssetLibrary, readModelPlacements } from '../app/src/contracts/asset-library.ts'
import { assertLayoutMatches, DatasetValidationError, validateDatasetContract } from '../app/src/contracts/validate-dataset.ts'
import { readEvents, readFacility } from '../app/src/contracts/warehouse.ts'
import { describeCsvFacility, importCsv } from '../app/src/datasource/csv.ts'

const [, , eventsPath, facilityPath, output] = process.argv
if (!output || process.argv.length !== 5) {
  console.error('Usage: npm run import:csv -- <events.csv> <facility.json> <new-bundle-directory>')
  process.exit(2)
}

const facility = readFacility(JSON.parse(await readFile(facilityPath, 'utf8')))
const events = await importCsv(await readFile(eventsPath, 'utf8'), facility)
const datasetId = createHash('sha256').update(JSON.stringify({ events, facility })).digest('hex')
const imported = describeCsvFacility(facility, events, datasetId)
assertLayoutMatches(imported.meta)
for (const warning of dimensionReview(imported.meta.layout)) console.warn(warning)
const problems = validateDatasetContract({
  meta: imported.meta,
  master: imported.master,
  events: readEvents(events, imported),
  handling: [],
})
if (problems.length) throw new DatasetValidationError(problems)

const placements = readModelPlacements(imported.meta.layout?.models)
if (placements.length) {
  const catalog = new URL('../app/public/models/library.json', import.meta.url)
  const modelIds = new Set(readAssetLibrary(JSON.parse(await readFile(catalog, 'utf8'))).map(model => model.id))
  const missingModels = placements.filter(placement => !modelIds.has(placement.model))
  if (missingModels.length) {
    throw new DatasetValidationError(missingModels.map(({ id, model }) => `model placement ${id}: unknown library model ${model}`))
  }
}

await mkdir(output)
const write = (name, data) => writeFile(join(output, name), JSON.stringify(data) + '\n', { flag: 'wx' })
await Promise.all([
  write('facility.json', imported),
  write('events.epcis.json', events),
  write('handling.json', []),
])
console.log(`Imported ${events.epcisBody.eventList.length} events into ${output}`)
const kept = new Set(events.epcisBody.eventList.flatMap(event => Object.keys(event['twin:record'].payload?.attributes ?? {})))
if (kept.size) console.log(`Kept as event attributes, not interpreted: ${[...kept].join(', ')}`)
