import { equipment, type Part } from './sdk'
import { cartonTransport } from './transport'
export default equipment({
  ...cartonTransport,
  id: 'vertical-lift',
  version: 1,
  title: 'Vertical lift',
  assumptions:
    'Each cartonization starts a request at this station. One carriage loads, rises, unloads and returns empty. Constant speed, no downstream blocking. Placement is illustrative.',
  fields: [
    { key: 'height', label: 'Lift height (m)', unit: 'm', min: 1, max: 20, step: 0.5 },
    { key: 'speed', label: 'Lift speed (m/s)', unit: 'm/s', min: 0.1, max: 4, step: 0.1 },
    { key: 'dwell', label: 'Dwell per stop (s)', unit: 's', min: 0, max: 60, step: 1 },
  ],
  baseline: { height: 5, speed: 1, dwell: 3 },
  examples: [{ name: 'Faster lift', settings: { height: 5, speed: 2, dwell: 3 } }],
  timing({ height, speed, dwell }) {
    return { durationMs: 1000 * (height / speed + 2 * dwell), gapMs: 2000 * (height / speed + dwell) }
  },
  render({ elapsed: loads, sinceStart: t }, { height, speed, dwell }) {
    const cycle = 2 * (height / speed + dwell)

    const y = Math.max(0, Math.min(height, (t - dwell) * speed, (cycle - t) * speed))
    const parts: Part[] = [-0.8, 0.8].map((x): Part => ({
      size: [0.12, height + 1, 0.18],
      offset: [x, (height + 1) / 2, 0],
      color: 0x536982,
    }))
    parts.push(
      { size: [1.7, 0.15, 1.2], offset: [0, y + 0.1, 0], color: 0xffac23 },
      { size: [1.7, 0.15, 0.2], offset: [0, height + 1, 0], color: 0x536982 },
    )
    if (loads.length) parts.push({ size: [0.6, 0.5, 0.5], offset: [0, y + 0.425, 0], color: 0xbc834a })
    return { parts, height: height + 1.5 }
  },
})
