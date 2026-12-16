import { replayZipEntries } from '../datasource/replay-zip'
import { readFacility, writeEvents, type EpcisEventDocument } from '../contracts/warehouse'
import { replayBundleFiles, validateReplayBundle } from '../datasource/bundle-files'
import { bundleFileName, inflateJson } from '../datasource/gzip'
import { localReplayInputs, type LocalReplayInputs } from '../datasource/local-replay'
import { replayModeOf, variant, type Mode, type Settings } from '../runtime/replay-variants'
import type { Dataset, DatasetSource } from '../contracts/replay'

export type Files = Record<string, Blob>
export interface Replay {
  files: Files
  dataset: Dataset
  mode: Mode
  source: DatasetSource
}
const json = (value: unknown) => new Blob([JSON.stringify(value)], { type: 'application/json' })
export const documents = (facility: unknown, events: unknown): Files => ({
  'facility.json': json(facility),
  'events.epcis.json': json(events),
  'handling.json': json([]),
})

export async function osprey() {
  const [facility, events] = await Promise.all([
    import('../examples/osprey/facility.json'),
    import('../examples/osprey/events.epcis.json'),
  ])
  return prepare(documents(facility.default, events.default))
}

export async function fromInput(input: LocalReplayInputs) {
  if (input.csv && input.facility) {
    const { csvDocuments } = await import('../datasource/csv-replay')
    const { facility, events } = await csvDocuments(input.csv, input.facility)
    return prepare(documents(facility, events))
  }
  if (input.archive) {
    const entries = await replayZipEntries(new Uint8Array(await input.archive.arrayBuffer()))
    const files = Object.entries(entries).map(([name, data]) => new File([new Uint8Array(data)], name))
    const replay = localReplayInputs(files)
    if (!replay || replay.archive)
      throw Error('Choose an exported replay ZIP. Agent handoffs must be built first.')
    return fromInputFiles(replay)
  }
  return fromInputFiles(input)
}
async function fromInputFiles(input: LocalReplayInputs) {
  const facility = input.files.get('facility.json')!
  const encoding = readFacility(JSON.parse(await facility.text())).meta.encoding
  const files: Files = { 'facility.json': facility }
  for (const key of ['events.epcis.json', 'handling.json']) {
    const name = bundleFileName(key, encoding)
    const file = input.files.get(name)
    if (!file) throw Error('Missing ' + name)
    files[name] = file
  }
  return prepare(files)
}

export async function prepare(files: Files): Promise<Replay> {
  const dataset = await validateReplayBundle(replayBundleFiles(async (name) => files[name].arrayBuffer()))
  const { meta, master, events, handling } = dataset
  const mode = replayModeOf(meta)
  return {
    files,
    dataset,
    mode,
    source: {
      meta: async () => meta,
      master: async () => master,
      events: async () => events,
      handling: async () => handling,
    },
  }
}

export async function fingerprint(files: Files) {
  const hashes = await Promise.all(
    Object.keys(files)
      .sort()
      .map(async (key) => new Uint8Array(await crypto.subtle.digest('SHA-256', await files[key].arrayBuffer()))),
  )
  const bytes = await crypto.subtle.digest('SHA-256', new Uint8Array(hashes.flatMap((a) => [...a])))
  return Array.from(new Uint8Array(bytes), (n) => n.toString(16).padStart(2, '0')).join('')
}

export async function model(base: Replay, mode: Mode, settings: Settings) {
  if (mode === 'recorded') return base
  const { meta, master, events, generated } = variant(base.dataset, mode, settings)
  const original = readFacility(JSON.parse(await base.files['facility.json'].text()))
  // Keep facility attributes Twin does not read. Generated picks have new IDs, so only
  // estimated routes keep the source's identifier maps and event source.
  const { epcisIdentifiers, eventSource, ...kept } = original
  const facility = {
    ...kept,
    master,
    meta,
    ...(mode === 'reconstructed' ? { epcisIdentifiers, eventSource } : {}),
  }
  const parent = await fingerprint(base.files)
  const parameters = mode === 'synthetic' ? settings : { workers: settings.workers }
  const id = await fingerprint({ parameters: json([parent, mode, parameters, 1]) })
  meta.source!.datasetId = id
  const doc = writeEvents(mode === 'synthetic' ? events : generated, facility, meta.windowEnd, id)
  if (mode === 'reconstructed') {
    const input = await inflateJson<EpcisEventDocument>(
      await base.files[bundleFileName('events.epcis.json', original.meta.encoding)].arrayBuffer(),
    )
    const originals = new Map(base.dataset.events.map((event, i) => [event.id, input.epcisBody.eventList[i]]))
    const moves = new Map(generated.map((event, i) => [event.id, doc.epcisBody.eventList[i]]))
    doc.epcisBody.eventList = events.map((e) => originals.get(e.id) ?? moves.get(e.id)!)
  }
  return prepare(documents({ ...facility, simulation: { version: 1, mode, settings: parameters, parent } }, doc))
}

/** The exported ZIP: the saved files byte for byte, uncompressed. */
export async function archive(files: Files) {
  const { zip } = await import('fflate')
  const entries = await Promise.all(
    Object.entries(files).map(async ([name, file]) => [name, new Uint8Array(await file.arrayBuffer())]),
  )
  return new Promise<Uint8Array>((resolve, reject) =>
    zip(Object.fromEntries(entries), { level: 0 }, (err, data) => (err ? reject(err) : resolve(data))),
  )
}

export async function download(files: Files) {
  const bytes = await archive(files)
  const url = URL.createObjectURL(new Blob([new Uint8Array(bytes)], { type: 'application/zip' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'warehouse-replay.zip'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 5000)
}
