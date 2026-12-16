import type { Dataset, DatasetSource } from '../contracts/replay.ts'
import { assertLayoutMatches, DatasetValidationError, validateDatasetContract } from '../contracts/validate-dataset.ts'
import { bundleFileName, inflateJson } from './gzip.ts'
import { WarehouseBundleSource } from './WarehouseBundleSource.ts'

export function replayBundleFiles(readFile: (name: string) => Promise<ArrayBuffer | Uint8Array>) {
  return new WarehouseBundleSource(async (name, encoding) => inflateJson(await readFile(bundleFileName(name, encoding))))
}

export async function validateReplayBundle(source: DatasetSource): Promise<Dataset> {
  const [meta, master, events, handling] = await Promise.all([source.meta(), source.master(), source.events(), source.handling()])
  const dataset = { meta, master, events, handling }
  assertLayoutMatches(meta)
  const problems = validateDatasetContract(dataset)
  if (problems.length) throw new DatasetValidationError(problems)
  return dataset
}
