import { expect, it } from 'vitest'
import type { Dataset } from '../app/src/contracts/replay'
import { indexHandoffs } from '../app/src/runtime/carton-transfer'

function fixture() {
  const ride = { type: 'CONVEY', actorId: 'box', fromLoc: 'counter', ts: 9000, payload: { path: [[1, 0.92, 2]] } }
  return {
    master: { locations: { counter: { pos: [1, 0, 3] } } },
    events: [
      {
        id: 'close',
        type: 'CARTONIZE',
        actorId: 'worker',
        refs: { lpn: 'box' },
        ts: 9000,
        toLoc: 'counter',
        payload: { modeledHandoff: 'counter-to-belt' },
      },
      ride,
      { ...ride, ts: 15000, fromLoc: 'sort' },
    ],
    handling: [
      {
        type: 'CARTON_CLOSE',
        lpn: 'box',
        operatorId: 'worker',
        fromLoc: 'counter',
        eventIds: ['close'],
        startTs: 1000,
        endTs: 9000,
      },
    ],
  } as unknown as Dataset
}

it('uses the trip starting at close even when the carton rides another belt later', () => {
  const index = indexHandoffs(fixture())
  expect(index.get(3)).toMatchObject([{ start: 3000, end: 9000, belt: [1, 0.92, 2] }])
  expect(index.has(2)).toBe(false)
})

it('does not infer a transfer from unmarked or mismatched records', () => {
  const ds = fixture()
  ds.events[0].payload = {}
  expect(indexHandoffs(ds).size).toBe(0)
  const mismatch = fixture()
  mismatch.handling[0].operatorId = 'other'
  expect(indexHandoffs(mismatch).size).toBe(0)
  const missing = fixture()
  missing.events.splice(1, 1)
  expect(indexHandoffs(missing).size).toBe(0)
})
