import type { Dataset, TwinEvent } from '../../contracts/replay'
import type { Study, StudyModule, Settings, Part, Field, Scenario } from './definition'
import { schedule, type Snapshot, type Station } from './network'
export type { Part, Settings, Field, Scenario, Snapshot, Dataset, TwinEvent }

export interface Equipment {
  id: string
  version: number
  title: string
  ports: StudyModule['ports']
  /** Return the input location for one normalized observation, or ignore it. */
  observe(event: TwinEvent, dataset: Dataset): string | undefined
  destinations?(dataset: Dataset): string[]
  fields: Field[]
  baseline: Settings
  examples: Scenario[]
  assumptions: string
  timing(settings: Settings): Pick<Station, 'durationMs' | 'gapMs' | 'resource'>
  render(frame: Snapshot, settings: Settings): { parts: Part[]; height: number }
  inspect?(frame: Snapshot, settings: Settings): Record<string, string | number>
  overlays?: Record<string, (frame: Snapshot, settings: Settings) => { text: string; parts: Part[] }>
  measures: Record<
    string,
    { label: string; unit?: string; value: (frame: Snapshot, settings: Settings) => number | null }
  >
}

const records = new WeakMap<Dataset, Map<Equipment, Map<string, TwinEvent[]>>>()
function observations(machine: Equipment, dataset: Dataset) {
  const index = records.get(dataset) ?? new Map<Equipment, Map<string, TwinEvent[]>>()
  records.set(dataset, index)
  let groups = index.get(machine)
  if (!groups) {
    groups = new Map()
    for (const event of dataset.events) {
      const id = machine.observe(event, dataset)
      if (!id || !Object.prototype.hasOwnProperty.call(dataset.master.locations, id)) continue
      const group = groups.get(id) ?? []
      group.push(event)
      groups.set(id, group)
    }
    index.set(machine, groups)
  }
  return groups
}
export function equipment(machine: Equipment): StudyModule {
  const { id, title, version, ports } = machine
  return {
    id,
    title,
    version,
    ports,
    machine,
    placements: (dataset) => [...observations(machine, dataset).keys()],
    bind: (dataset, placement) => lineStudy(dataset, [{ machine, placement }]),
  }
}

export interface Installation {
  machine: Equipment
  placement: string
}
export function destinations(machine: Equipment, dataset: Dataset) {
  return (machine.destinations?.(dataset) ?? [...observations(machine, dataset).keys()]).filter((id) =>
    Object.prototype.hasOwnProperty.call(dataset.master.locations, id),
  )
}
export function lineStudy(dataset: Dataset, line: Installation[]): Study {
  if (!line.length) throw Error('Missing equipment')
  const first = line[0]
  const events = observations(first.machine, dataset).get(first.placement)
  if (!events?.length) throw Error('No matching observations')
  const arrivals = events.map(({ id, ts }) => ({ id, ts, load: first.machine.ports.input }))
  const fields: Field[] = [],
    examples: Scenario[] = [],
    measures: [string, string, string][] = []
  const baseline: Record<string, number> = {}
  const key = (i: number, k: string) => (i ? i + '.' + k : k)
  const label = (i: number, k: string) =>
    line.length === 1 ? k : line[i].machine.title + ' (' + line[i].placement + ') · ' + k
  const overlays = new Map<string, { index: number; draw: NonNullable<Equipment['overlays']>[string] }>()
  const used = new Set<string>()
  line.forEach(({ machine: m, placement }, i) => {
    if (used.has(placement) || (i && !destinations(m, dataset).includes(placement)))
      throw Error('Invalid station placement')
    used.add(placement)
    if (i && line[i - 1].machine.ports.output !== m.ports.input) throw Error('Incompatible handoff')
    for (const f of m.fields) {
      fields.push({ ...f, key: key(i, f.key), label: label(i, f.label) })
      baseline[key(i, f.key)] = m.baseline[f.key]
    }
    for (const [k, v] of Object.entries(m.measures)) measures.push([key(i, k), label(i, v.label), v.unit ?? ''])
    for (const [k, draw] of Object.entries(m.overlays ?? {}))
      overlays.set(placement + ' · ' + k, { index: i, draw })
  })
  line.forEach(({ machine: m, placement }, i) => {
    for (const example of m.examples) {
      const settings = { ...baseline }
      for (const [k, v] of Object.entries(example.settings)) settings[key(i, k)] = v
      examples.push({ name: line.length > 1 ? placement + ' · ' + example.name : example.name, settings })
    }
  })
  return {
    fields,
    examples,
    baseline,
    measures,
    workload: arrivals.length + ' baseline inputs · ' + line.map((s) => s.placement).join(' → '),
    assumptions:
      line.map((s) => s.machine.assumptions).join(' ') +
      (line.length > 1
        ? ' Only the first station receives replay inputs. Handoffs are immediate with unlimited queues.'
        : ''),
    simulate(settings) {
      const configs = line.map(({ machine: m }, i) =>
        Object.fromEntries(m.fields.map((f) => [f.key, settings[key(i, f.key)]])),
      )
      const lanes = schedule(
        line.map(({ machine, placement }, i) => ({
          id: placement,
          ports: machine.ports,
          ...machine.timing(configs[i]),
        })),
        arrivals,
      )
      const metrics: Record<string, number | null> = {}
      line.forEach(({ machine: m }, i) => {
        const end = lanes[i].at(dataset.meta.windowEnd)
        for (const [k, v] of Object.entries(m.measures)) metrics[key(i, k)] = v.value(end, configs[i])
      })
      return {
        metrics,
        overlays: [...overlays.keys()],
        firstActivity: lanes[0].departures[0].started,
        at(time, overlay) {
          const selected = overlay ? overlays.get(overlay) : undefined
          const inspection: { title: string; rows: Record<string, string | number> }[] = []
          const summaries: string[] = []
          const markers = line.map(({ machine: m, placement: id }, i) => {
            const frame = lanes[i].at(time)
            const config = configs[i]
            const extra = selected?.index === i ? selected.draw(frame, config) : undefined
            const model = m.render(frame, config)
            const text = frame.busy + ' in transit · ' + frame.waiting + ' waiting'
            summaries.push(id + ' · ' + frame.completed + ' delivered · ' + text)
            inspection.push({
              title: m.title + ' · ' + id,
              rows: {
                'Active source event': frame.active?.id ?? 'Idle',
                Completed: frame.completed,
                Waiting: frame.waiting,
                ...m.inspect?.(frame, config),
              },
            })
            return {
              id,
              text: extra?.text ?? text,
              height: model.height,
              parts: extra ? [...model.parts, ...extra.parts] : model.parts,
            }
          })
          return { summary: summaries.join(' / '), markers, inspection }
        },
      }
    },
  }
}

export function connect(source: StudyModule, tail: Installation[]): StudyModule {
  if (!tail.length) return source
  const machine = source.machine
  if (!machine) throw Error('This study cannot feed a line')
  const end = tail[tail.length - 1].machine
  return {
    ...source,
    id: JSON.stringify([source.id, ...tail.map((t) => [t.machine.id, t.placement])]),
    title: [source.title, ...tail.map((t) => t.machine.title)].join(' → '),
    ports: {
      input: source.ports.input,
      output: end.ports.output,
      operation: [source, ...tail.map((t) => t.machine)]
        .map((m) => m.ports.operation)
        .filter(Boolean)
        .join(' → '),
    },
    bind: (dataset, placement) => lineStudy(dataset, [{ machine, placement }, ...tail]),
  }
}
