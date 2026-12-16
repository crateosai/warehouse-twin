import type { Dataset } from '../../contracts/replay'

export type Settings = Readonly<Record<string, number>>
export interface Scenario {
  name: string
  settings: Settings
}
export interface Field {
  key: string
  label: string
  unit: string
  min: number
  max: number
  step: number
  select?: boolean
}
type Vector = [number, number, number]
/** Size and center offset in metres relative to the marker location, with Y up. */
export interface Part {
  shape?: 'box' | 'cylinder'
  yaw?: number
  size: Vector
  offset: Vector
  color: number
}
/** Use one marker per master location ID. Height places the label above that location. */
export interface Marker {
  id: string
  text: string
  height?: number
  parts?: Part[]
}
/**
 * Return shift totals keyed by measure ID. Use null for an unavailable measurement.
 * at() takes replay timestamps in milliseconds and must support arbitrary seeks.
 */
export interface StudyRun {
  firstActivity?: number
  hideActors?: boolean
  overlays?: string[]
  overlay?: string
  metrics: Record<string, number | null>
  at(
    time: number,
    overlay?: string,
  ): {
    summary: string
    markers: Marker[]
    inspection?: { title: string; rows: Record<string, string | number> }[]
  }
}
export interface Study {
  workload: string
  assumptions: string
  fields: Field[]
  baseline: Settings
  examples: Scenario[]
  measures: readonly (readonly [string, string, string])[]
  simulate(settings: Settings): StudyRun
}
/**
 * Default-export a StudyModule from a sibling *.study.ts file for build-time discovery.
 * Return no placements when the replay lacks evidence for this workload. Bind one
 * placement to the same baseline inputs for every variant, including the baseline.
 * Keep simulation outputs separate from recorded events. Ports describe the study's
 * material boundary. Changing load type requires a named conversion operation.
 *
 * See lift.study.ts for a single-carriage queue and belt.study.ts for concurrent loads.
 * Exercise new modules in tests/study-library.test.ts and verification/study-library.mjs.
 */
export interface StudyModule {
  machine?: import('./sdk').Equipment
  id: string
  version: number
  title: string
  ports: { input: string; output: string; operation?: string }
  placements(dataset: Dataset): string[]
  bind(dataset: Dataset, placement: string): Study
}
export function catalog(modules: StudyModule[]) {
  const ids = new Set<string>()
  for (const { id, version, ports } of modules) {
    if (ids.has(id)) throw Error('Duplicate study ' + id)
    if (
      !/^[a-z][a-z0-9-]*$/.test(id) ||
      !Number.isSafeInteger(version) ||
      version < 1 ||
      !ports.input ||
      !ports.output
    )
      throw Error('Invalid study ' + id)
    if (ports.input !== ports.output && !ports.operation?.trim())
      throw Error('Missing conversion operation for ' + id)
    ids.add(id)
  }
  return modules
}
export function bindStudy(module: StudyModule, dataset: Dataset, placement: string) {
  if (!module.placements(dataset).includes(placement)) throw Error('Unsupported placement')
  const study = module.bind(dataset, placement)
  const { fields, measures } = study
  if (
    new Set(fields.map((f) => f.key)).size !== fields.length ||
    new Set(measures.map((m) => m[0])).size !== measures.length
  )
    throw Error('Duplicate field or measure')
  function check(settings: Settings) {
    if (Object.keys(settings).length !== fields.length) throw Error('Unexpected settings')
    for (const { key, min, max, step } of fields) {
      const value = settings[key]
      const ticks = (value - min) / step
      if (
        ![min, max, step, value, ticks].every(Number.isFinite) ||
        step <= 0 ||
        value < min ||
        value > max ||
        Math.abs(ticks - Math.round(ticks)) > 1e-7
      )
        throw Error('Invalid setting ' + key)
    }
  }
  check(study.baseline)
  study.examples.forEach((s) => check(s.settings))
  return {
    ...study,
    simulate(settings: Settings) {
      check(settings)
      const run = study.simulate(settings)
      for (const [key] of measures)
        if (run.metrics[key] !== null && !Number.isFinite(run.metrics[key]))
          throw Error('Missing or invalid measure ' + key)
      return run
    },
  }
}
