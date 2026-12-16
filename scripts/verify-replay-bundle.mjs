import { dimensionReview } from '../app/src/contracts/dimensions.ts'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { readAssetLibrary, readModelPlacements } from '../app/src/contracts/asset-library.ts'
import { replayBundleFiles, validateReplayBundle } from '../app/src/datasource/bundle-files.ts'

const [, , directory] = process.argv
if (!directory || process.argv.length !== 3) {
  console.error('Usage: npm run verify:bundle -- <replay-bundle-directory>')
  process.exit(2)
}

try {
  const source = replayBundleFiles(name => readFile(join(directory, name)))
  const { meta, master, events, handling } = await validateReplayBundle(source)
  const modelPlacements = readModelPlacements(meta.layout?.models)
  if (modelPlacements.length) {
    const catalog = new URL('../app/public/models/library.json', import.meta.url)
    const modelIds = new Set(readAssetLibrary(JSON.parse(await readFile(catalog, 'utf8'))).map(entry => entry.id))
    for (const { id, model } of modelPlacements) {
      if (!modelIds.has(model)) throw new Error(`Model placement ${id} references unknown library model ${model}`)
    }
  }

  console.log(JSON.stringify({
    site: master.facility.id,
    locations: Object.keys(master.locations).length,
    events: events.length,
    handling: handling.length,
    dimensionReview: dimensionReview(meta.layout),
    grounding: meta.grounding ?? null,
  }, null, 2))
} catch (error) {
  console.error(error instanceof Error ? error.message : String(error))
  if (directory === 'app/public/dataset' && error?.code === 'ENOENT') {
    console.error('Missing demo files. Run npm run prepare:demo or copy dataset/ from the extracted viewer into app/public/dataset/.')
  }
  process.exitCode = 1
}
