import { expect, it } from 'vitest'
import type { Dataset } from '../app/src/contracts/replay'
import { adaptiveSnapshotInterval } from '../app/src/runtime/load'

it('honors a smaller requested checkpoint target without exceeding the memory budget', () => {
  const day = 16 * 60 * 60 * 1000
  const dataset = {
    meta: { windowStart: 0, windowEnd: day, runtime: { snapshotTarget: 128 } },
    master: { inventory: {}, resources: {}, orders: {} },
  } as Dataset
  expect(adaptiveSnapshotInterval(dataset)).toBe(day / 128)
  expect(adaptiveSnapshotInterval(dataset, 50000)).toBe(day / 40)
})
