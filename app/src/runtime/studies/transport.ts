import type { Equipment } from './sdk'
export const cartonTransport = {
  ports: { input: 'CARTON', output: 'CARTON' },
  observe: (event) => (event.type === 'CARTONIZE' ? event.toLoc : undefined),
  measures: {
    completed: { label: 'Cartons delivered', value: (f) => f.completed },
    waiting: { label: 'Waiting at shift end', value: (f) => f.waiting },
    busy: { label: 'In transit at shift end', value: (f) => f.busy },
  },
} satisfies Pick<Equipment, 'ports' | 'observe' | 'measures'>
