import { readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { expect, it } from 'vitest'
import type { Dataset } from '../app/src/contracts/replay'
import { studies } from '../app/src/ui/study-library'
import { bindStudy } from '../app/src/runtime/studies/definition'
import { schedule } from '../app/src/runtime/studies/network'
import { connect } from '../app/src/runtime/studies/sdk'

const wrapper = studies.find((m) => m.id === 'pallet-wrapper')!
const transfer = studies.find((m) => m.id === 'pallet-transfer')!
function facility(stand: string, dock: string) {
  return {
    master: { locations: { [stand]: { pos: [1, 0, 2] }, [dock]: { pos: [8, 0, 1] } } },
    meta: { windowEnd: 110000 },
    events: ['PALLET', 'WORKER', 'CARTON', 'PALLET'].map((kind, i) => ({
      id: 'event-' + i,
      ts: 0,
      fromLoc: stand,
      toLoc: dock,
      type: 'PALLETIZE',
      payload: { kind },
      refs: {},
    })),
  } as unknown as Dataset
}
it('discovers the wrapper through the SDK with no registration or equipment branch in core', () => {
  expect(wrapper.machine?.version).toBe(1)
  const src = resolve(import.meta.dirname, '../app/src')
  const entry = 'runtime/studies/pallet-wrapper.study.ts'
  for (const path of readdirSync(src, { recursive: true }).map(String)) {
    if (!/\.tsx?$/.test(path)) continue
    const code = readFileSync(resolve(src, path), 'utf8')
    if (path === entry) {
      expect([...code.matchAll(/from ['"]([^'"]+)['"]/g)].map((match) => match[1])).toEqual(['./sdk'])
    } else expect(code, path).not.toMatch(/pallet[-_ ]?wrapper|queue pressure|turntable speed/i)
  }
})
it.each([
  ['Stand', 'Dock'],
  ['North-15', 'South-03'],
])('simulates recorded pallet departures at %s without counting workers or cartons', (stand, dock) => {
  const dataset = facility(stand, dock)
  const before = JSON.stringify(dataset)
  expect(wrapper.placements(dataset)).toEqual([stand])
  const line = connect(wrapper, [{ machine: transfer.machine!, placement: dock }])
  const study = bindStudy(line, dataset, stand)
  const base = study.simulate(study.baseline)
  expect(base.metrics).toMatchObject({ completed: 2, '1.completed': 1, cycle: 50 })
  const fast = study.simulate({ ...study.baseline, rpm: 16 })
  expect(fast.metrics).toMatchObject({ completed: 2, '1.completed': 2, cycle: 40 })
  expect(base.at(49999).inspection?.[1].rows['Active source event']).toBe('Idle')
  expect(base.at(50000).inspection?.[1].rows['Active source event']).toBe('event-0')
  expect(base.at(50000).inspection?.[0].rows['Active source event']).toBe('event-3')
  const frame = base.at(11000, base.overlays![0])
  expect(frame.markers.map((m) => m.id)).toEqual([stand, dock])
  expect(frame.markers[0].text).toBe('1 pallet queued')
  expect(frame.markers[0].parts?.[0].yaw).toBeCloseTo(Math.PI * 0.4)
  expect(frame.inspection?.[0].rows['Machine state']).toBe('Wrapping')
  expect(base.at(11000).markers[0].parts?.length).toBe(frame.markers[0].parts!.length - 1)
  expect(base.at(0).inspection?.[0].rows['Machine state']).toBe('Loading')
  expect(base.at(11000, base.overlays![0])).toEqual(frame)
  expect(() => study.simulate({ ...study.baseline, rpm: 0 })).toThrow(/rpm/)
  expect(() => study.simulate({ ...study.baseline, '1.seconds': -1 })).toThrow()
  expect(JSON.stringify(dataset)).toBe(before)
})
it('arbitrates shared capacity, preserves identities and requires explicit conversions', () => {
  const inputs = ['b', 'a'].map((id) => ({ id, ts: 0, load: 'PALLET' }))
  const a = { id: 'a', durationMs: 10, ports: wrapper.ports, resource: 'crew' }
  const b = { ...a, id: 'b', durationMs: 5 }
  const shared = schedule([a, b], inputs)
  expect(shared[1].departures.map((d) => [d.id, d.ts])).toEqual([
    ['a', 15],
    ['b', 30],
  ])
  expect(schedule([a, { ...b, resource: 'other' }], inputs)[1].departures[1].ts).toBe(25)
  expect(() => schedule([a, a], inputs)).toThrow(/Duplicate/)
  expect(() => schedule([a, { ...b, ports: { input: 'TOTE', output: 'TOTE' } }], inputs)).toThrow(/handoff/)
  const ports = { input: 'PALLET', output: 'CASE' }
  expect(() => schedule([{ ...a, ports }], inputs)).toThrow(/conversion/)
  expect(
    schedule([{ ...a, ports: { ...ports, operation: 'Depalletize' } }], inputs)[0].departures[0],
  ).toMatchObject({ input: 'PALLET', load: 'CASE', operation: 'Depalletize' })
  expect(() => schedule([{ ...a, durationMs: NaN }], inputs)).toThrow(/timing/)
  expect(() => schedule([a], [inputs[0], inputs[0]])).toThrow(/arrival/)
})
