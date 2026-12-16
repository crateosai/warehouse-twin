import type { Dataset, ServiceLevel } from '../contracts/replay'

const ORDER: ServiceLevel[] = ['EXPRESS', 'STANDARD', 'ECONOMY']

/** The service levels the replay carries, from its orders, events and wave plans, in display order. */
export function serviceLevelsIn(dataset: Pick<Dataset, 'master' | 'events'>): ServiceLevel[] {
  const found = new Set<string>()
  for (const order of Object.values(dataset.master.orders ?? {})) found.add(order.service)
  for (const event of dataset.events) {
    if (event.payload?.service) found.add(event.payload.service)
    for (const [service, planned] of Object.entries(event.payload?.plannedByService ?? {}))
      if (planned) found.add(service)
  }
  return ORDER.filter((service) => found.has(service))
}
