import { readFile, stat } from 'node:fs/promises'
import { join } from 'node:path'
import { applyStock } from '../app/src/contracts/stock.ts'
import { replayModeOf } from '../app/src/contracts/replay-mode.ts'
import { replayBundleFiles, validateReplayBundle } from '../app/src/datasource/bundle-files.ts'
import { replayZipEntries } from '../app/src/datasource/replay-zip.ts'

async function source(path) {
  if ((await stat(path)).isDirectory()) return replayBundleFiles(name => readFile(join(path, name)))
  const files = await replayZipEntries(await readFile(path))
  return replayBundleFiles(async name => {
    if (!files[name]) throw Error('Missing ' + name)
    return files[name]
  })
}

async function stock(path, location, sku) {
  const { meta, master, events } = await validateReplayBundle(await source(path))
  const key = location + '|' + sku
  if (!Object.hasOwn(master.locations, location) || !Object.hasOwn(master.skus, sku))
    throw Error('Unknown location or SKU')
  if (!Object.hasOwn(master.inventory, key)) throw Error('Opening count unavailable for ' + key)
  const balance = { ...master.inventory }
  for (const event of events) {
    const problem = applyStock(balance, event, master.inventory)
    if (problem) throw Error(problem)
  }
  return {
    version: '1.0.0', site: master.facility.id, location, sku, unit: 'lowest-pickable-unit',
    windowStart: meta.windowStart, windowEnd: meta.windowEnd, mode: replayModeOf(meta),
    sourceKind: meta.source?.kind ?? null, datasetId: meta.source?.datasetId ?? null,
    inventoryOrigin: meta.grounding?.inventory ?? null,
    opening: master.inventory[key], closing: balance[key],
  }
}

try {
  if (process.argv.length !== 5) throw Error('Usage: npm run -s read:stock -- <directory-or-zip> <location> <sku>')
  console.log(JSON.stringify(await stock(...process.argv.slice(2))))
} catch (error) {
  console.error(error instanceof Error ? error.message : String(error))
  process.exitCode = 1
}
