import { equipment, type Part } from './sdk'

const baseline = { turns: 8, rpm: 12, handling: 10 }
const duration = ({ turns, rpm, handling }: Readonly<Record<string, number>>) => (60 * turns) / rpm + handling

export default equipment({
  id: 'pallet-wrapper',
  version: 1,
  title: 'Pallet wrapper',
  ports: { input: 'PALLET', output: 'PALLET' },
  observe: (event) => (event.type === 'PALLETIZE' && event.payload?.kind === 'PALLET' ? event.fromLoc : undefined),
  assumptions:
    'One baseline pallet departure creates one simulated request at its stand. The departure time is a demand proxy. Wrap cycles use constant turntable speed and a fixed handling allowance. Baseline shipments remain unchanged.',
  fields: [
    { key: 'turns', label: 'Film turns', unit: 'turns', min: 1, max: 40, step: 1 },
    { key: 'rpm', label: 'Turntable speed (rpm)', unit: 'rpm', min: 1, max: 30, step: 1 },
    { key: 'handling', label: 'Handling time (s)', unit: 's', min: 0, max: 180, step: 1 },
  ],
  baseline,
  examples: [{ name: 'Faster turntable', settings: { ...baseline, rpm: 16 } }],
  timing: (settings) => ({ durationMs: 1000 * duration(settings) }),
  measures: {
    completed: { label: 'Pallets wrapped', value: (f) => f.completed },
    waiting: { label: 'Wrapper queue at shift end', value: (f) => f.waiting },
    cycle: { label: 'Wrap cycle', unit: ' s', value: (_, settings) => duration(settings) },
  },
  inspect: (frame, settings) => ({
    'Machine state': frame.busy ? (frame.sinceStart < settings.handling ? 'Loading' : 'Wrapping') : 'Idle',
    'Cycle (s)': +duration(settings).toFixed(1),
  }),
  overlays: {
    'Queue pressure': (frame) => ({
      text: frame.waiting + (frame.waiting === 1 ? ' pallet queued' : ' pallets queued'),
      parts: [
        {
          shape: 'cylinder',
          size: [2.8, 0.04, 2.8],
          offset: [0, 0.04, 0],
          color: frame.waiting ? 0xef4444 : 0x22c55e,
        },
      ],
    }),
  },
  render(frame, { turns, rpm, handling }) {
    const yaw = frame.busy ? (Math.max(0, frame.sinceStart - handling) * rpm * Math.PI) / 30 : 0
    const progress = yaw / (2 * Math.PI * turns)
    const parts: Part[] = [
      { shape: 'cylinder', size: [2, 0.18, 2], offset: [0, 0.12, 0], color: 0x334155, yaw },
      { size: [0.52, 0.18, 1.1], offset: [-1.17, 0.12, 0], color: 0x334155 },
      { size: [0.23, 2.55, 0.26], offset: [-1.23, 1.45, 0], color: 0xe99b23 },
      { size: [0.28, 0.25, 0.32], offset: [-1.23, 2.7, 0], color: 0x374151 },
      { shape: 'cylinder', size: [0.22, 0.58, 0.22], offset: [-1.02, 0.56 + progress * 1.27, 0], color: 0xe2e8f0 },
      {
        shape: 'cylinder',
        size: [0.12, 0.2, 0.12],
        offset: [-1.23, 2.93, 0],
        color: frame.busy ? 0x16a34a : 0x94a3b8,
      },
    ]
    if (frame.busy) {
      parts.push({ size: [1.24, 0.15, 1.04], offset: [0, 0.29, 0], color: 0x966538, yaw })
      for (let level = 0; level < 4; level++)
        parts.push({
          size: [1.18, 0.36, 0.98],
          offset: [0, 0.56 + level * 0.38, 0],
          color: level < progress * 4 ? 0xbed2dd : 0xd9a15d,
          yaw,
        })
    }
    return { height: 3.25, parts }
  },
})
