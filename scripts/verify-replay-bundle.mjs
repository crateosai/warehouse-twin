import { dimensionReview } from '../app/src/contracts/dimensions.ts'
import { readFile, stat } from 'node:fs/promises'
import { join } from 'node:path'
import { readAssetLibrary, readModelPlacements } from '../app/src/contracts/asset-library.ts'
import { replayBundleFiles, validateReplayBundle } from '../app/src/datasource/bundle-files.ts'

import { replayZipEntries } from '../app/src/datasource/replay-zip.ts'

const [, , input] = process.argv
if (!input || process.argv.length !== 3) {
  console.error('Usage: npm run verify:bundle -- <directory-or-zip>')
  process.exit(2)
}

try {
  const info = await stat(input)
  const directory = info.isDirectory()
  if (!directory && !info.isFile()) throw Error('Expected a directory or regular ZIP file')
  if (!directory && info.size > 256 * 1024 * 1024) throw Error('Replay ZIP input exceeds 256 MiB')
  const files = directory ? undefined : await replayZipEntries(await readFile(input))
  const source = replayBundleFiles(async name => {
    if (!files) return readFile(join(input, name))
    if (!files[name]) throw Error('Missing ' + name)
    return files[name]
  })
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
  if (input === 'app/public/dataset' && error?.code === 'ENOENT') {
    console.error('Missing demo files. Run npm run prepare:demo or copy dataset/ from the extracted viewer into app/public/dataset/.')
  }
  process.exitCode = 1
}
