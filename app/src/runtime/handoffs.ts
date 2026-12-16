import type { Dataset } from '../contracts/replay'

export interface Port {
  location: string
  load: string
}

export interface Handoff {
  output: Port
  input: Port
}

export function handoffPorts(dataset: Dataset) {
  const outputs = new Map<string, Port>()
  const inputs = new Map<string, Port>()
  for (const event of dataset.events) {
    if (!event.fromLoc || !event.toLoc || event.fromLoc === event.toLoc) continue
    if (!dataset.master.locations[event.fromLoc] || !dataset.master.locations[event.toLoc]) continue
    const load =
      event.type === 'TOTE_TO_PACK'
        ? 'TOTE'
        : event.type === 'CONVEY' || event.type === 'PALLETIZE'
          ? event.payload?.kind
          : undefined
    if (typeof load !== 'string' || !load) continue
    outputs.set(JSON.stringify([event.fromLoc, load]), { location: event.fromLoc, load })
    inputs.set(JSON.stringify([event.toLoc, load]), { location: event.toLoc, load })
  }
  return { outputs: [...outputs.values()], inputs: [...inputs.values()] }
}

export function handoffProblem({ output, input }: Handoff, links: Handoff[]) {
  if (output.location === input.location) return 'Choose a different destination.'
  if (output.load !== input.load) return 'Different loads require an explicit conversion operation.'
  if (
    links.some(
      (link) =>
        link.output.location === output.location &&
        link.input.location === input.location &&
        link.input.load === input.load,
    )
  ) {
    return 'This handoff is already in the draft.'
  }
}
