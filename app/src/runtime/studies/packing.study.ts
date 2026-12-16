import { packingInput, recordsPackStep, simulatePacking } from '../packing-study'
import type { StudyModule, Scenario } from './definition'
const workloads = new WeakMap<Parameters<typeof packingInput>[0], ReturnType<typeof packingInput>>()
function workload(dataset: Parameters<typeof packingInput>[0]) {
  const cached = workloads.get(dataset)
  if (cached) return cached
  const input = packingInput(dataset)
  workloads.set(dataset, input)
  return input
}
export default {
  id: 'packing',
  title: 'Packing',
  version: 1,
  ports: { input: 'TOTE', output: 'CARTON', operation: 'Cartonize' },
  placements(dataset) {
    return workload(dataset).jobs.length ? ['Pack stations'] : []
  },
  bind(dataset) {
    const input = workload(dataset)
    const capacity = input.stations.length
    // A day that closes cartons at the pick station has no pack step. The model still adds one,
    // so the heading and the assumptions say that its baseline is not a record of the day.
    const modeled = !recordsPackStep(dataset)
    const baseline = { stations: Math.min(2, capacity), interval: 60 }
    const examples: Scenario[] = [{ name: 'Faster release', settings: { ...baseline, interval: 45 } }]
    if (capacity > 2) {
      examples.unshift({ name: 'Extra station', settings: { ...baseline, stations: 3 } })
      examples.push({ name: 'Both changes', settings: { stations: 3, interval: 45 } })
    }
    return {
      workload:
        input.jobs.length.toLocaleString() +
        ' orders · ' +
        capacity +
        ' available stations' +
        (modeled ? ' · no pack step in this replay' : ''),
      assumptions:
        (modeled
          ? 'This replay records no pack step. The model adds one after the last pick of each order, at the stations where its cartons close. The baseline is modeled and is not a record of this day. '
          : '') +
        'Orders queue after the last confirmed pick. Wait includes release delay. Times include orders packed by shift end. Input handling durations are used where available. ' +
        input.assumed +
        ' cartons assume 90 seconds each.',
      fields: [
        {
          key: 'stations',
          label: 'Staffed pack stations',
          unit: 'stations',
          min: 1,
          max: capacity,
          step: 1,
          select: true,
        },
        { key: 'interval', label: 'Release interval (seconds)', unit: 's', min: 0, max: 3600, step: 1 },
      ],
      baseline,
      examples,
      measures: [
        ['completed', 'Orders packed', ''],
        ['cycle', 'First pick to packed · p90', ' min'],
        ['wait', 'Packing wait · p90', ' min'],
      ],
      simulate({ stations, interval }) {
        const run = simulatePacking(input, { stations, interval })
        const { completed, cycle, wait } = run
        return {
          metrics: { completed, cycle, wait },
          at(t) {
            const frame = run.at(t)
            return {
              summary:
                frame.completed +
                ' packed · ' +
                frame.waiting +
                ' waiting · ' +
                frame.stations.filter((s) => s.order).length +
                '/' +
                stations +
                ' busy',
              markers: frame.stations.map((s) => ({ id: s.id, text: s.order ?? 'Idle' })),
            }
          },
        }
      },
    }
  },
} satisfies StudyModule
