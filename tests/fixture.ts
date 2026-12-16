import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { gunzipSync } from 'node:zlib'
import { WarehouseBundleSource } from '../app/src/datasource/WarehouseBundleSource'
import type { Dataset } from '../app/src/contracts/replay'

export const DATASET_DIR = join(import.meta.dirname, '..', 'app', 'public', 'dataset')

export class FileBundleSource extends WarehouseBundleSource {
  constructor(dir: string = DATASET_DIR) {
    super(async (name, encoding) => {
      const bytes = await readFile(join(dir, encoding === 'gzip' ? name + '.gz' : name))
      return JSON.parse((encoding === 'gzip' ? gunzipSync(bytes) : bytes).toString('utf8'))
    })
  }
}

let loaded: Promise<Dataset> | undefined

export function bundle(): Promise<Dataset> {
  loaded ??= (async () => {
    const source = new FileBundleSource()
    const [meta, master, events, handling] = await Promise.all([
      source.meta(), source.master(), source.events(), source.handling(),
    ])
    return { meta, master, events, handling }
  })()
  return loaded
}

export function seededRandom(seed: number): () => number {
  let state = seed >>> 0
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0
    return state / 0x100000000
  }
}
