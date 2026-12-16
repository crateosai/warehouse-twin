import { dimensionReview } from '../app/src/contracts/dimensions.ts'
import { once } from 'node:events'
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { gzipSync, gunzipSync } from 'node:zlib'
import { describeFacility, readEvents, readFacility, writeEvents } from '../app/src/contracts/warehouse.ts'

const root = fileURLToPath(new URL('../', import.meta.url))
const output = join(root, 'app/public/dataset')
const baseline = join(root, 'generator/fixtures/seed-42')

async function convert(input, target) {
  const meta = JSON.parse(await readFile(join(input, 'meta.json'), 'utf8'))
  const decode = async (name) => {
    const bytes = await readFile(join(input, `${name}.json${meta.encoding === 'gzip' ? '.gz' : ''}`))
    return JSON.parse(meta.encoding === 'gzip' ? gunzipSync(bytes) : bytes)
  }
  const [master, events, handling] = await Promise.all(['master', 'events', 'handling'].map(decode))
  const windowEnd = events.reduce((end, event) => Math.max(end, event.ts + (event.durMs ?? 0)), meta.windowEnd)
  const facility = readFacility(describeFacility({ meta: { ...meta, windowEnd, encoding: 'gzip' }, master }))
  for (const warning of dimensionReview(facility.meta.layout)) console.warn(warning)
  const datasetId = createHash('sha256').update(JSON.stringify([facility.site, events])).digest('hex')
  const epcis = writeEvents(events, facility, windowEnd, datasetId)
  readEvents(epcis, facility)
  await mkdir(target, { recursive: true })
  await Promise.all([
    writeFile(join(target, 'facility.json'), JSON.stringify(facility) + '\n'),
    writeFile(join(target, 'events.epcis.json.gz'), gzipSync(JSON.stringify(epcis))),
    writeFile(join(target, 'handling.json.gz'), gzipSync(JSON.stringify(handling))),
  ])
  console.log(`${facility.site} to ${target} (${events.length} events)`)
}

const scratch = await mkdtemp(join(tmpdir(), 'twin-amr-'))
try {
  console.log('[1/3] Preparing the conventional shift…')
  await convert(baseline, output)
  console.log('[2/3] Simulating robot picking. This can take several minutes.')
  const start = Date.now()
  const run = spawn(process.env.PYTHON ?? 'python3.11', [
    'generator/generate.py', '--config', 'generator/studies/amr-zone.json',
    '--scenario', 'generator/studies/amr-zone.robots.json', '--out', scratch,
  ], { cwd: root, stdio: 'inherit' })
  const progress = setInterval(() => {
    console.log(`Robot simulation running for ${Math.floor((Date.now() - start) / 1000)} seconds…`)
  }, 15000)
  try {
    const [code, signal] = await once(run, 'close')
    if (code !== 0) throw new Error(`Robot simulation failed (${signal ?? code})`)
  } finally {
    clearInterval(progress)
  }
  console.log('[3/3] Validating and saving the robot replay…')
  await convert(scratch, join(output, 'amr'))
  console.log('Demos ready. Run npm run dev to start the viewer.')
} finally {
  await rm(scratch, { recursive: true, force: true })
}
