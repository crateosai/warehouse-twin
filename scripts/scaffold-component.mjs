import { mkdir, writeFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'

const [, , kind, output] = process.argv
if (process.argv.length !== 4 || !/^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/.test(kind) || !output) {
  console.error('Usage: npm run scaffold:component -- <lowercase-component-kind> <new-directory>')
  process.exit(2)
}

const directory = resolve(output)
const binding = kind.replace(/-([a-z0-9])/g, (_, character) => character.toUpperCase())
const source = `import { BeltPath, readBeltDimensions } from './belt-path.ts'
import type { ComponentModule } from './component.ts'

export const create${binding[0].toUpperCase()}${binding.slice(1)}Module: ComponentModule = {
  kind: '${kind}',
  events: [],
  read(id, definition, locations) {
    const name = \`component \${id}\`
    const dimensions = readBeltDimensions(name, definition)
    const belt = new BeltPath(name, definition.fromLocation, definition.toLocation, definition.path, dimensions, locations)
    return {
      id,
      kind: '${kind}',
      belts: [belt.geometry],
      eventProblem: event => belt.eventProblem(name, event),
      withMotion: event => belt.withMotion(event),
    }
  },
}
`

const example = {
  component: { id: `${kind}-1`, kind, fromLocation: 'in', toLocation: 'out', width: 0.8, clearance: 2.6,
    path: [[4, 0.9, 4], [12, 0.9, 4]] },
  handoffLocations: {
    in: { id: 'in', type: 'PACK_INDUCT', zone: 'PACK', pos: [4, 0.9, 4] },
    out: { id: 'out', type: 'PACK_BUILD', zone: 'PACK', pos: [12, 0.9, 4] },
  },
}

const instructions = `# Extend Twin with ${kind}

Copy ${kind}.ts to app/src/contracts. The starter describes a belt-based component with two handoff locations and supports the shared equipment state event.

Use the Twin extension guide at docs/extending-twin.md to register the kind and add its facility schema. Place the example component and matching handoff locations in a synthetic facility. If the behavior needs a new event, give it one replay flow owner and add the type to the published event profile.

Verify a valid handoff, a rejected connection, and a deterministic replay. Exercise the component in two configurations and record a browser or headless result in the pull request.
`

await mkdir(dirname(directory), { recursive: true })
await mkdir(directory)
await Promise.all([
  writeFile(join(directory, `${kind}.ts`), source, { flag: 'wx' }),
  writeFile(join(directory, 'fixture.json'), `${JSON.stringify(example, null, 2)}\n`, { flag: 'wx' }),
  writeFile(join(directory, 'README.md'), instructions, { flag: 'wx' }),
])
console.log(directory)
