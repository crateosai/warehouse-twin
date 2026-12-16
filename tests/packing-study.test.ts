import { expect, it } from 'vitest'
import { simulatePacking, type PackingInput } from '../app/src/runtime/packing-study'
import { handoffProblem } from '../app/src/runtime/handoffs'

const input: PackingInput = {
  jobs: ['first', 'second', 'third'].map((id) => ({ id, firstPick: 0, ready: 60000, serviceMs: 90000 })),
  stations: ['A', 'B'],
  assumed: 0,
  end: 240000,
}

it('limits packing to staffed stations and counts only completions in the shift', () => {
  const single = simulatePacking(input, { stations: 1, interval: 0 })
  expect(single.completed).toBe(2)
  expect(single.wait).toBe(1.5)
  expect(single.cycle).toBe(4)
  expect(single.at(150000)).toEqual({ completed: 1, waiting: 1, stations: [{ id: 'A', order: 'second' }] })
  expect(single.at(59999).waiting).toBe(0)
  expect(single.at(60000).waiting).toBe(2)
  expect(single.at(240000).completed).toBe(single.completed)
})

it('distinguishes the release constraint from capacity and reproduces matched runs', () => {
  const policy = { stations: 2, interval: 0 }
  const parallel = simulatePacking(input, policy)
  expect(parallel.completed).toBe(3)
  expect(simulatePacking(input, { ...policy, interval: 60 }).completed).toBe(2)
  expect(simulatePacking(input, policy).at(60000)).toEqual(parallel.at(60000))
  expect(simulatePacking({ ...input, end: 1000 }, policy).wait).toBeNull()
  expect(() => simulatePacking(input, { ...policy, stations: 3 })).toThrow()
  expect(() => simulatePacking(input, { ...policy, interval: -1 })).toThrow()
})

it('rejects incompatible material, repeated handoffs and self connections', () => {
  const output = { location: 'A', load: 'CARTON' }
  const input = { location: 'B', load: 'CARTON' }
  const link = { output, input }
  expect(handoffProblem(link, [])).toBeUndefined()
  expect(handoffProblem(link, [link])).toMatch(/already/)
  expect(handoffProblem({ output, input: output }, [])).toMatch(/destination/)
  expect(handoffProblem({ output, input: { ...input, load: 'TOTE' } }, [])).toMatch(/conversion/)
})
