import { deepStrictEqual } from 'node:assert'
import { readFile } from 'node:fs/promises'

const observationsPath = process.argv[2]
if (!observationsPath || process.argv.length !== 3) {
  console.error('Usage: node verification/check-replay.mjs <observed-replay.json>')
  process.exit(2)
}

const baselinePath = new URL('./baselines/warehouse-seed-42.json', import.meta.url)
const readJson = async (path) => JSON.parse(await readFile(path, 'utf8'))
const [expected, actual] = await Promise.all([readJson(baselinePath), readJson(observationsPath)])

deepStrictEqual(actual.dataset, expected.dataset, 'Replay dataset identity and event count')
deepStrictEqual(actual.fixtureSha256, expected.fixtureSha256, 'Synthetic source fixture SHA-256 digests')
deepStrictEqual(actual.samplePick, expected.samplePick, 'Representative pick')
for (const [name, checkpoint] of Object.entries(expected.states)) {
  deepStrictEqual(actual.states[name], checkpoint, `Replay checkpoint ${name}`)
}

console.log(`Replay parity verified at ${Object.keys(expected.states).length} checkpoints`)
