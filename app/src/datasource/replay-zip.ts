export async function replayZipEntries(bytes: Uint8Array) {
  const { unzipSync } = await import('fflate')
  let total = 0
  const entries = unzipSync(bytes, {
    filter(e) {
      if (!/^(facility\.json|(?:events\.epcis|handling)\.json(?:\.gz)?)$/.test(e.name)) return false
      total += e.originalSize
      if (total > 256 * 1024 * 1024) throw Error('Replay ZIP exceeds 256 MiB. Open the extracted files instead.')
      return true
    },
  })
  return entries
}
