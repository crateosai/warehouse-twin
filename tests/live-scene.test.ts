import { expect, it } from 'vitest'
import type { LivePick } from '../app/src/contracts/live'
import type { Location } from '../app/src/contracts/replay'
import { buildLivePicks, livePickFrameNeedsImmediatePaint } from '../app/src/scene/livePicks'
import type { Palette } from '../app/src/scene/palette'

it('skips unchanged marker uploads while preserving selection, expiry and theme updates', () => {
  const locations: Record<string, Location> = {
    A: { id: 'A', pos: [1, 0, 2], type: 'EACH_PICK', zone: 'PICK' },
    B: { id: 'B', pos: [4, 0, 2], type: 'EACH_PICK', zone: 'PICK' },
  }
  const markers = buildLivePicks(locations)
  const palette = { selected: 0xffcc00, highlight: 0x0011ff } as Palette
  const pick = (location: string, receivedAt: number): LivePick => ({
    location, receivedAt, id: `${location}-${receivedAt}`, eventId: `${location}-${receivedAt}`,
    sku: 'SKU-1', quantity: 1, eventTime: receivedAt,
  })
  const picks = new Map([['A', pick('A', 10)], ['B', pick('B', 20)]])
  const frame = { picks, at: 20, selectedFace: 'B', zone: 'PICK' }
  try {
    expect(markers.apply(frame, palette)).toBe(true)
    const version = markers.mesh.instanceMatrix.version
    expect(markers.locationAt(0)).toBe('B')
    const repeat = { ...frame, at: 30, picks: new Map([...picks, ['A', pick('A', 30)]]) }
    expect(markers.apply(repeat, palette)).toBe(false)
    expect(markers.mesh.instanceMatrix.version).toBe(version)
    expect(markers.apply({ ...repeat, selectedFace: 'A' }, palette)).toBe(true)
    expect(markers.locationAt(0)).toBe('A')
    expect(markers.apply({ ...repeat, selectedFace: 'A' }, { ...palette, selected: 0x11ff00 })).toBe(true)
    expect(markers.apply({ ...repeat, at: 31_000 }, palette)).toBe(true)
    expect(markers.mesh.count).toBe(1)
    expect(markers.locationAt(0)).toBe('B')
  } finally {
    markers.dispose()
  }
})

it('updates markers immediately when a user seeks or returns to live', () => {
  const live = { picks: new Map(), at: 1_000, selectedFace: 'A', zone: 'PICK' }
  const paused = { ...live, historical: true }
  const rewound = { ...paused, picks: new Map(), at: 500 }
  expect(livePickFrameNeedsImmediatePaint({ ...live, picks: new Map(), at: 1_001 }, live)).toBe(false)
  expect(livePickFrameNeedsImmediatePaint(paused, live)).toBe(true)
  expect(livePickFrameNeedsImmediatePaint(rewound, paused)).toBe(true)
  expect(livePickFrameNeedsImmediatePaint(live, rewound)).toBe(true)
})
