import type { Dataset } from './replay.ts'

export function replayModeOf(meta: Dataset['meta']) {
  if (meta.source?.adapter === 'twin-reconstructed') return 'reconstructed'
  return meta.source?.adapter === 'twin-synthetic' ||
    meta.source?.kind === 'synthetic' ||
    (!meta.source && meta.seed !== undefined)
    ? 'synthetic'
    : 'recorded'
}
