import { equipment, type Part } from './sdk'
import { cartonTransport } from './transport'
export default equipment({
  ...cartonTransport,
  id: 'transfer-belt',
  version: 1,
  title: 'Transfer belt',
  assumptions:
    'Cartonizations feed a constant-speed belt. Multiple cartons travel together at a minimum center spacing. No downstream blocking. Placement is illustrative.',
  fields: [
    { key: 'length', label: 'Belt length (m)', unit: 'm', min: 1, max: 30, step: 1 },
    { key: 'speed', label: 'Belt speed (m/s)', unit: 'm/s', min: 0.1, max: 3, step: 0.1 },
    { key: 'pitch', label: 'Carton spacing (m)', unit: 'm', min: 0.6, max: 5, step: 0.1 },
  ],
  baseline: { length: 6, speed: 0.5, pitch: 1 },
  examples: [{ name: 'Closer spacing', settings: { length: 6, speed: 0.5, pitch: 0.7 } }],
  timing({ length, speed, pitch }) {
    return { durationMs: (length / speed) * 1000, gapMs: (pitch / speed) * 1000 }
  },
  render({ elapsed: loads }, { length, speed }) {
    return {
      height: 2,
      parts: [
        { size: [length, 0.15, 1], offset: [length / 2, 0.8, 0], color: 0x334155 },
        ...[0.2, length - 0.2].map((x): Part => ({
          size: [0.12, 0.75, 0.9],
          offset: [x, 0.375, 0],
          color: 0x8293aa,
        })),
        ...loads.map((t): Part => ({ size: [0.5, 0.5, 0.5], offset: [t * speed, 1.125, 0], color: 0xbc834a })),
      ],
    }
  },
})
