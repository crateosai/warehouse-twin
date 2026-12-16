export interface LocalReplayInputs {
  files: ReadonlyMap<string, File>
  archive?: File
  csv?: File
  facility?: File
}

export function localReplayInputs(files: readonly File[]): LocalReplayInputs | undefined {
  const byName = new Map<string, File>()
  const duplicates = new Set<string>()
  for (const file of files) {
    const name = file.name.toLowerCase()
    if (byName.has(name)) duplicates.add(name)
    byName.set(name, file)
  }
  for (const name of duplicates) byName.delete(name)

  if (files.length === 1 && /\.zip$/i.test(files[0].name)) return { files: byName, archive: files[0] }
  if (byName.has('facility.json')) {
    const bundle = ['', '.gz'].some((suffix) =>
      ['events.epcis.json', 'handling.json'].every((name) => byName.has(name + suffix)),
    )
    if (bundle) return { files: byName }
  }
  const csv = files.filter((file) => /\.csv$/i.test(file.name))
  const facility = files.filter((file) => /\.json$/i.test(file.name))
  if (csv.length === 1 && facility.length === 1) return { files: byName, csv: csv[0], facility: facility[0] }
}
