import assert from 'node:assert/strict'
import { cp, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { build } from 'vite'

const root = await mkdtemp(resolve(tmpdir(), 'twin-discovery-'))
const source = resolve(import.meta.dirname, '../app/src')
const original = resolve(source, 'runtime/studies/pallet-wrapper.study.ts')
async function load(name) {
  const output = resolve(root, name)
  await build({
    root,
    configFile: false,
    logLevel: 'error',
    resolve: { alias: { '@': root } },
    build: {
      ssr: resolve(root, 'ui/study-library.ts'),
      outDir: output,
      rollupOptions: { output: { entryFileNames: 'catalog.mjs' } },
    },
  })
  return (await import(pathToFileURL(resolve(output, 'catalog.mjs')).href)).studies
}
try {
  await cp(source, root, { recursive: true, filter: (path) => path !== original })
  const before = await load('before')
  assert(!before.some((module) => module.id === 'pallet-wrapper'))
  const probe = (await readFile(original, 'utf8')).replace("'pallet-wrapper'", "'discovery-probe'")
  await writeFile(resolve(root, 'runtime/studies/probe.study.ts'), probe, { flag: 'wx' })
  const after = await load('after')
  assert.deepEqual(after.map((m) => m.id).sort(), [...before.map((m) => m.id), 'discovery-probe'].sort())
  const installed = after.find((m) => m.id === 'discovery-probe')
  const dataset = {
    master: { locations: { S: { pos: [0, 0, 0] } } },
    meta: { windowEnd: 60000 },
    events: [{ id: 'one', ts: 0, fromLoc: 'S', type: 'PALLETIZE', payload: { kind: 'PALLET' } }],
  }
  const study = installed.bind(dataset, 'S')
  assert.equal(study.simulate(study.baseline).metrics.completed, 1)
  console.log('PASS: one new module discovered and executed after adding a single file')
} finally {
  await rm(root, { recursive: true, force: true })
}
