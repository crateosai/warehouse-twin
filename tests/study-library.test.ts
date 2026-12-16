import { expect, it } from 'vitest'
import * as THREE from 'three'
import type { Dataset } from '../app/src/contracts/replay'
import { bindStudy, catalog } from '../app/src/runtime/studies/definition'
import { studies } from '../app/src/ui/study-library'
import { studyLayer } from '../app/src/scene/study-layer'

const dataset = {
  master: { locations: { A: { pos: [2, 0, 3] }, B: { pos: [6, 0, 4] } } },
  meta: { windowEnd: 12000 },
  events: ['A', 'B', 'A', 'unknown'].map((toLoc, i) => ({
    id: String(i),
    ts: 0,
    type: 'CARTONIZE',
    toLoc,
    refs: {},
  })),
} as unknown as Dataset
const lift = studies.find((m) => m.id === 'vertical-lift')!
const belt = studies.find((m) => m.id === 'transfer-belt')!

it('discovers equipment without a central list and rejects ambiguous registrations', () => {
  expect(lift.placements(dataset)).toEqual(['A', 'B'])
  expect(() => catalog([lift, lift])).toThrow(/Duplicate/)
  expect(() => catalog([{ ...lift, ports: { input: 'TOTE', output: 'CARTON' } }])).toThrow(/conversion/)
  expect(() => bindStudy(lift, dataset, 'unknown')).toThrow(/placement/)
  const study = bindStudy(lift, dataset, 'A')
  for (const speed of [0, NaN, Infinity, 4.1, 0.15])
    expect(() => study.simulate({ ...study.baseline, speed })).toThrow(/speed/)
  expect(() => study.simulate({ ...study.baseline, fake: 1 })).toThrow()
})
it('serializes lift trips, delivers before returning, and restores the carriage on seek', () => {
  const study = bindStudy(lift, dataset, 'A')
  const run = study.simulate(study.baseline)
  expect(run.metrics).toEqual({ completed: 1, waiting: 1, busy: 0 })
  const frame = run.at(5000)
  expect(frame.markers[0].parts?.[2].offset[1]).toBeCloseTo(2.1)
  expect(run.at(11000).summary).toContain('1 delivered')
  expect(run.at(16000).summary).toContain('1 in transit · 0 waiting')
  expect(run.at(5000)).toEqual(frame)
  expect(run.at(-1).summary).toContain('0 waiting')
})
it('allows concurrent loads and isolates stations and scenarios', () => {
  const study = bindStudy(belt, dataset, 'A')
  const run = study.simulate(study.baseline)
  expect(run.at(2000).summary).toContain('2 in transit')
  expect(run.metrics).toEqual({ completed: 1, waiting: 0, busy: 1 })
  expect(study.simulate({ ...study.baseline, speed: 1 }).metrics.completed).toBe(2)
  expect(bindStudy(belt, dataset, 'B').simulate(study.baseline).metrics.busy).toBe(0)
  expect(run.metrics.completed).toBe(1)
})
it('moves real meshes, clears on exit and releases resources when changing studies', () => {
  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera()
  const host = { appendChild() {} } as unknown as HTMLElement
  const previous = globalThis.document
  try {
    globalThis.document = { createElement: () => ({ dataset: {}, style: {}, remove() {} }) } as unknown as Document
    const layer = studyLayer(scene, host, dataset)
    const study = bindStudy(lift, dataset, 'B')
    const run = study.simulate(study.baseline)
    layer.update(run, 0, camera)
    expect(scene.children).toHaveLength(5)
    const carriage = scene.children[2]
    expect(carriage.position.toArray()).toEqual([6, 0.1, 4])
    layer.update(run, 5000, camera)
    expect(carriage.position.y).toBeCloseTo(2.1)
    let disposed = false
    ;(carriage as THREE.Mesh<THREE.BoxGeometry, THREE.MeshStandardMaterial>).material.addEventListener(
      'dispose',
      () => {
        disposed = true
      },
    )
    layer.update(undefined, 5000, camera)
    expect(scene.children).toHaveLength(0)
    expect(disposed).toBe(true)
    layer.dispose()
  } finally {
    if (previous) globalThis.document = previous
    else Reflect.deleteProperty(globalThis, 'document')
  }
})
it('says when the packing baseline is modeled because the replay records no pack step', () => {
  const packing = studies.find((m) => m.id === 'packing')!
  const event = (id: string, type: string, extra: object) => ({ id, ts: 1000, type, refs: { orderId: 'O1', lpn: 'C1' }, ...extra })
  const build = (steps: object[]) =>
    ({
      master: { locations: { ST: { pos: [0, 0, 0] } } },
      meta: { windowEnd: 600000 },
      events: [event('pick', 'PICK_CONFIRM', { fromLoc: 'ST' }), event('carton', 'CARTONIZE', { toLoc: 'ST' }), ...steps],
    }) as unknown as Dataset
  // Cartons closed at the pick station and sent on by belt: the study still runs, and labels its pack step as modeled.
  const modeled = bindStudy(packing, build([]), 'Pack stations')
  expect(modeled.workload).toBe('1 orders · 1 available stations · no pack step in this replay')
  expect(modeled.assumptions).toMatch(/^This replay records no pack step\./)
  const recorded = bindStudy(packing, build([event('done', 'PACK_COMPLETE', { fromLoc: 'ST', payload: { handleMs: 30000 } })]), 'Pack stations')
  expect(recorded.workload).toBe('1 orders · 1 available stations')
  expect(recorded.assumptions).toMatch(/^Orders queue after the last confirmed pick\./)
})
