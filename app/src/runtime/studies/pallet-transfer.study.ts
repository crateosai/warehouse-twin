import { equipment, type Part } from './sdk'

export default equipment({
  id: 'pallet-transfer',
  title: 'Pallet transfer',
  version: 1,
  ports: { input: 'PALLET', output: 'PALLET' },
  observe: (event) => (event.type === 'PALLETIZE' && event.payload?.kind === 'PALLET' ? event.toLoc : undefined),
  fields: [{ key: 'seconds', label: 'Transfer time (s)', unit: 's', min: 1, max: 600, step: 1 }],
  baseline: { seconds: 20 },
  examples: [{ name: 'Quick transfer', settings: { seconds: 10 } }],
  assumptions:
    'One transfer table moves a pallet at a time. Standalone demand uses the start of each baseline pallet haul as a proxy for demand at its destination.',
  timing: ({ seconds }) => ({ durationMs: seconds * 1000 }),
  measures: {
    completed: { label: 'Pallets transferred', value: (f) => f.completed },
    waiting: { label: 'Transfer queue at shift end', value: (f) => f.waiting },
  },
  render(frame, { seconds }) {
    const parts: Part[] = [{ size: [3, 0.18, 1.5], offset: [0, 0.3, 0], color: 0x475569 }]
    for (let i = 0; i < 12; i++)
      parts.push({ size: [0.13, 0.08, 1.4], offset: [i * 0.24 - 1.32, 0.42, 0], color: 0x94a3b8 })
    if (frame.busy)
      parts.push({
        size: [1.2, 1, 1],
        offset: [(frame.sinceStart / seconds) * 1.8 - 0.9, 0.96, 0],
        color: 0xcd914e,
      })
    return { height: 2, parts }
  },
})
