import { copyFile, mkdir, readFile, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { gunzipSync, gzipSync } from 'node:zlib'

const [, , build] = process.argv
if (!build || process.argv.length !== 3) {
  console.error('Usage: node verification/prepare-contract-cases.mjs <local-build-directory>')
  process.exit(2)
}

const data = join(resolve(build), 'dataset')
const baseline = JSON.parse(await readFile(new URL('./baselines/warehouse-seed-42.json', import.meta.url), 'utf8'))
const original = JSON.parse(gunzipSync(await readFile(join(data, 'events.epcis.json.gz'))).toString('utf8'))
const pick = original.epcisBody.eventList.find(event => event.eventID.endsWith(`:${baseline.samplePick.id}`))
if (pick?.type !== 'ObjectEvent') throw new Error('The reference pick is missing from the EPCIS event list')

async function writeCase(name, document, handling = undefined) {
  const destination = join(data, name)
  await mkdir(destination)
  const handlingFile = join(destination, 'handling.json.gz')
  await Promise.all([
    copyFile(join(data, 'facility.json'), join(destination, 'facility.json')),
    handling === undefined
      ? copyFile(join(data, 'handling.json.gz'), handlingFile)
      : writeFile(handlingFile, gzipSync(JSON.stringify(handling))),
    writeFile(join(destination, 'events.epcis.json.gz'), gzipSync(JSON.stringify(document))),
  ])
}

const onePick = { ...original, epcisBody: { ...original.epcisBody, eventList: [pick] } }
await writeCase('missing-timestamp', {
  ...onePick,
  epcisBody: { ...onePick.epcisBody, eventList: [{ ...pick, eventTime: undefined }] },
}, [])
await writeCase('unknown-sku', {
  ...onePick,
  epcisBody: { ...onePick.epcisBody, eventList: [{
    ...pick,
    quantityList: [{ ...pick.quantityList[0], epcClass: 'urn:crateos:twin:item:UNKNOWN-SKU' }],
  }] },
}, [])
await writeCase('unsupported-profile', { ...onePick, 'twin:warehouseVersion': '99.0.0' }, [])

for (const [name, location] of [['moved-pick', 'A11E01-L1'], ['invalid-bin', 'UNKNOWN-BIN']]) {
  pick.readPoint.id = `urn:crateos:twin:location:${location}`
  await writeCase(name, onePick, [])
}
