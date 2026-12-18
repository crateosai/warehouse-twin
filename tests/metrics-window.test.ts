import { expect, it } from 'vitest'
import type { Dataset } from '../app/src/contracts/replay'
import { dayMetrics, valueAt } from '../app/src/runtime/metrics'

it('never reports a future pick and includes the partial final minute', () => {
  const start = 1000
  const end = start + 85000
  const dataset = {
    meta: { windowStart: start, windowEnd: end },
    events: [
      { id: 'first', type: 'PICK_CONFIRM', ts: start + 30000, refs: {}, payload: { qty: 1 } },
      { id: 'outside', type: 'PICK_CONFIRM', ts: end + 1, refs: {}, payload: { qty: 1 } },
      { id: 'last', type: 'PICK_CONFIRM', ts: end, refs: {}, payload: { qty: 1 } },
    ],
  } as Dataset
  const metrics = dayMetrics(dataset)
  expect(metrics.times).toEqual([start, start + 60000, end])
  expect(valueAt(metrics, 'linesPicked', start + 20000)).toBe(0)
  expect(valueAt(metrics, 'linesPicked', start + 60000)).toBe(1)
  expect(valueAt(metrics, 'linesPicked', end - 1)).toBe(1)
  expect(valueAt(metrics, 'linesPicked', end)).toBe(2)
})
