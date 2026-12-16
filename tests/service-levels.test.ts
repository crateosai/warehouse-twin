import { expect, it } from 'vitest'
import type { Dataset } from '../app/src/contracts/replay'
import { serviceLevelsIn } from '../app/src/runtime/service-levels'

const replay = (orders: string[], events: object[] = []) =>
  ({
    master: { orders: Object.fromEntries(orders.map((service, i) => [`O${i}`, { id: `O${i}`, service }])) },
    events,
  }) as unknown as Pick<Dataset, 'master' | 'events'>

it('lists only the service levels the replay carries, in display order', () => {
  expect(serviceLevelsIn(replay(['STANDARD', 'STANDARD']))).toEqual(['STANDARD'])
  expect(serviceLevelsIn(replay(['ECONOMY', 'EXPRESS', 'STANDARD']))).toEqual(['EXPRESS', 'STANDARD', 'ECONOMY'])
  expect(serviceLevelsIn(replay([]))).toEqual([])
})
it('reads levels from events and wave plans when orders are absent, ignoring empty plans', () => {
  const events = [
    { type: 'WAVE_RELEASE', payload: { plannedByService: { STANDARD: 4, EXPRESS: 0 } } },
    { type: 'PICK_CONFIRM', payload: { service: 'ECONOMY' } },
  ]
  expect(serviceLevelsIn(replay([], events))).toEqual(['STANDARD', 'ECONOMY'])
})
