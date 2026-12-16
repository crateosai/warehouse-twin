import { readFileSync } from 'node:fs'
import { Box3, InstancedMesh, Matrix4, Vector3 } from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { expect, it } from 'vitest'
import { layoutOf } from '../app/src/config/layout'
import { dimensionReview, storageModules } from '../app/src/contracts/dimensions'
import { validateDatasetContract } from '../app/src/contracts/validate-dataset'
import { osprey } from '../app/src/library/bundles'
import { TWIN_TOKENS, type Palette } from '../app/src/scene/palette'
import { buildDressing } from '../app/src/scene/dressing'
import { buildRacking } from '../app/src/scene/racking'
import { FileBundleSource } from './fixture'

const palette = Object.fromEntries(TWIN_TOKENS.map((token) => [token, 0x8899aa])) as Palette

it('keeps every inferred bay inside its parent footprint in either orientation', () => {
  for (const [w, d, n] of [
    [4, 5, 8],
    [5, 4, 8],
    [1.2, 0.5, 1],
    [0.6, 2.5, 2],
    [1.2, 2.7, 6],
  ]) {
    const bays = [...storageModules([3, 0, 7], [w, 2, d], 'shelving')]
    expect(bays).toHaveLength(n)
    bays.forEach(({ x, z, sx, sz, depth, span }, index) => {
      expect(depth).toBeLessThanOrEqual(0.6)
      expect(span).toBeLessThanOrEqual(1.25)
      expect(Math.abs(x - 3) + sx / 2).toBeLessThanOrEqual(w / 2 + 1e-6)
      expect(Math.abs(z - 7) + sz / 2).toBeLessThanOrEqual(d / 2 + 1e-6)
      for (const b of bays.slice(0, index))
        expect(Math.abs(b.x - x) >= sx - 1e-6 || Math.abs(b.z - z) >= sz - 1e-6).toBe(true)
    })
  }
})

it('validates storage scale at the dataset boundary and flags equipment for review', async () => {
  const { dataset } = await osprey()
  const area = { id: 'north', position: [4, 0, 2], size: [4, 2, 5] }
  const storage = { bays: [area] }
  expect(dimensionReview({ storage })).toEqual([expect.stringContaining('8 inferred sections')])
  const components = [
    { kind: 'conveyor', id: 'C', width: 40 },
    { kind: 'sorter', id: 'S', width: 50 },
    { kind: 'shuttle-storage', id: 'A', geometry: { tote: [6, 0.2, 0.4] } },
  ]
  expect(dimensionReview({ components })).toHaveLength(3)
  for (const edge of [0, -1, NaN, 10000]) {
    area.size[0] = edge
    expect(
      validateDatasetContract({ ...dataset, meta: { ...dataset.meta, layout: { storage } } }).join(' '),
    ).toMatch(/storage/i)
  }
})

it('renders bounded stock and decks without multiplying source locations or draw batches', async () => {
  const { dataset } = await osprey()
  const layout = layoutOf(dataset)
  const before = JSON.stringify(dataset.master)
  const rack = buildRacking(layout, dataset.master, palette)
  expect(JSON.stringify(dataset.master)).toBe(before)
  expect(rack.faceLocationIds).toHaveLength(4)
  const matrix = new Matrix4()
  for (const [name, maxSpan, maxDepth] of [
    ['decks', 1.25, 0.6],
    ['stock', 0.6, 0.5],
  ] as const) {
    const mesh = rack.group.getObjectByName(name) as InstancedMesh
    expect(mesh.count).toBeGreaterThan(32)
    for (let i = 0; i < mesh.count; i++) {
      mesh.getMatrixAt(i, matrix)
      const { x, z } = new Vector3().setFromMatrixScale(matrix)
      expect(Math.max(x, z)).toBeLessThanOrEqual(maxSpan)
      expect(Math.min(x, z)).toBeLessThanOrEqual(maxDepth + 1e-6)
    }
  }
})

it('keeps mixed generated storage instanced and pallet beams separate from picking shelves', async () => {
  const source = new FileBundleSource()
  const master = await source.master()
  const layout = layoutOf({ master, meta: await source.meta(), events: [], handling: [] })
  const start = performance.now()
  const rack = buildRacking(layout, master, palette)
  const meshes: Record<string, number> = {}
  rack.group.traverse((node) => {
    if (node instanceof InstancedMesh && node.name) meshes[node.name] = node.count
  })
  console.log({ buildMs: Math.round(performance.now() - start), meshes })
  expect(meshes.beams).toBeGreaterThan(0)
  expect(meshes['shelf-posts']).toBeGreaterThan(0)
  expect(Object.keys(meshes).length).toBeLessThanOrEqual(6)
})

it('checks every registered GLB against its authored XYZ envelope in metres', async () => {
  const models = new URL('../app/public/models/', import.meta.url)
  for (const { id, boundsM } of JSON.parse(readFileSync(new URL('library.json', models), 'utf8')).models) {
    expect(boundsM, id).toHaveLength(3)
    const buffer = Uint8Array.from(readFileSync(new URL(id + '.glb', models)))
    const { scene } = await new GLTFLoader().parseAsync(buffer.buffer, '')
    const size = new Box3().setFromObject(scene, true).getSize(new Vector3()).toArray()
    size.forEach((v, i) => {
      const [min, max] = boundsM[i]
      expect(min).toBeGreaterThan(0)
      expect(v, id).toBeGreaterThanOrEqual(min)
      expect(v, id).toBeLessThanOrEqual(max)
    })
  }
})

it('keeps the front cap on the low cutaway while preserving door and explicit heights', async () => {
  const {dataset}=await osprey()
  const layout={...layoutOf(dataset),doors:[] as ReturnType<typeof layoutOf>['doors']}
  const cap = () => {
    const dressing=buildDressing({layout,master:dataset.master,palette})
    const mesh=dressing.group.getObjectByName('dressing:parapet')!.children[0] as InstancedMesh
    const matrix=new Matrix4()
    mesh.getMatrixAt(0,matrix)
    dressing.dispose()
    return matrix.elements[13]
  }
  expect(cap()).toBeCloseTo(0.62)
  layout.doors.push({id:'D',kind:'out',x:4,z:0})
  expect(cap()).toBeCloseTo(5.62)
  layout.envelopeHeight=3
  expect(cap()).toBeCloseTo(3.12)
})
