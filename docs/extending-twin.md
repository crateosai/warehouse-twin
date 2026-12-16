# Extend Warehouse Twin

| Change | Entry point | Proof to include |
|---|---|---|
| Reconfigure supported equipment | Facility layout and named handoffs | Validated layout and replay of a representative transfer |
| Add a visual model | Blender source, GLB, and catalog entry | Rebuild result, synthetic placement, and screenshot |
| Import another WMS, WES, or fleet feed | Source adapter and facility mapping | A source record traced to a normalized event, plus a rejected input |
| Simulate equipment using existing observations | [Equipment SDK](#simulate-a-line) | A baseline and a variant with the same input events |
| Add equipment behavior | Registered component and replay flow | Two upstream configurations, event ownership, a rejected connection, and replay evidence |

## Simulate a line

Open the robot demo and choose **Compose**. Select **Pallet wrapper** and a pallet stand. Choose **Pallet transfer** as the downstream equipment, select a staging location and click **Connect station**. Open **Configure scenarios** and run the comparison. In any result, choose **View replay**, then **First activity**. Open **Inspect simulation** to see which recorded event supplied the pallet. If the original forklift obscures the machine, select **Hide baseline actors**.

A departure from the stand supplies a timestamp for simulated demand. The replay contains a separate worker movement at the same time. The [wrapper](../app/src/runtime/studies/pallet-wrapper.study.ts) accepts only the pallet movement. Its baseline uses eight turns at 12 rpm plus ten seconds of handling. That gives a 50-second cycle. A shorter cycle can leave the shift total unchanged when pallets arrive far apart.

### Add a machine

Create a sibling file named `<id>.study.ts` in [runtime/studies](../app/src/runtime/studies/). Default-export `equipment({...})` from the [SDK](../app/src/runtime/studies/sdk.ts). The build discovers trusted source files. A warehouse upload cannot install executable code.

- Choose a stable ID and positive integer version. Declare the input and output loads in `ports`. Give any change in load type an explicit `operation`.
- Return a location ID from `observe` for each source event that creates a request. Return `undefined` for unrelated events. Use `destinations` to offer downstream placements beyond those with baseline demand.
- Give each numeric field a unit, bounds and step. Supply baseline values, example scenarios and the assumptions an operator needs to interpret them.
- Return `durationMs` from `timing`. Set `gapMs` when the minimum time between starts differs from the cycle time. A belt can admit another load before delivery. A lift may need to return empty. Stations that share an exclusive resource use the same `resource` key.
- Describe geometry in metres relative to the placement. The renderer accepts boxes and cylinders with yaw in radians. Use `inspect` for live values, `overlays` for selectable labels and geometry, and `measures` for the comparison table. Replay seeks can go backward, so derive each frame from the supplied snapshot.

The scheduler runs an ordered line with one station per location. Only the first station reads observations. Later stations receive one load per upstream completion, with the original event ID. Transfers take no time unless the line includes an explicit transfer stage. Queues have unlimited capacity. The model omits blocking, branching, batching and collisions. Recorded inventory, routes and warehouse overlays stay unchanged.

Run `npm run verify:composition` and add fixture tests for your machine. The gate builds a scratch catalog without the wrapper, adds a renamed copy as a single file, then checks discovery and simulation. To check the browser after building and serving the demos, run `node verification/pallet-wrapper.mjs http://127.0.0.1:8812/` with the URL of your preview.

## Component modules

Use the [sorter](../app/src/contracts/sorter.ts) and [conveyor](../app/src/contracts/conveyor.ts) as references. A component owns the rules for reading its configuration and checking its events. Add the kind to the [component registry](../app/src/contracts/component-registry.ts), describe its wire format in the [facility schema](../schemas/facility.schema.json), and keep the public shape versioned. Use named master locations for the handoffs and stable IDs for both equipment and events.

When a component introduces a new event kind, define it in the event contract and give it one [replay flow](../app/src/flows/index.ts). Keep reducers deterministic. Keep source I/O in the adapter and rendering in the viewer. Headless components can supply geometry descriptions that the renderer can batch.

For a belt-based starter, generate a module and a synthetic configuration in a new directory:

```sh
npm run scaffold:component -- transfer-deck .local/transfer-deck
```

The generator writes only the starter files. Read their guide to register the kind, connect the fixture, and choose the events it should own. For a sorter example, the same component receives cartons from a packing station or from a conveyor. Both configurations use the same replay flow.

### Updating an extension from the conveyor prototype

Use `componentRegistry.read` in place of `readConveyors`. The loaded dataset and site layout expose the instances as `components`. Read a component's renderable belt paths through `belts` and send event checks through `componentRegistry.eventProblem`. Existing v1 facility and event files continue to load through the normal bundle reader.

## Checks before review

Prepare the synthetic datasets with the [quick start](../README.md#run-from-source). Run these from the repo root:

```sh
npm run verify:extension
npm run verify:scale
```

For a wire format change, validate the GS1 and Twin schemas and replay an existing bundle. For visible changes, run the [browser journeys](../verification/README.md). Include the exact revision, a fixture, expected and observed results, and a screenshot or trace in the PR. Describe what an operator can do with the result.

For a performance change, state the workload, machine, viewport, and renderer fidelity. Report replay load and seek latency separately from scene construction and rendering. The scale check budgets equipment batches and checkpoints. It reports wall-clock times without imposing a machine-independent timing threshold. [Scale verification](../verification/README.md#scale)

Use [AGENTS.md](../AGENTS.md) and the [extension skill](../.agents/skills/extend-twin/SKILL.md) with your coding agent. These guides and commands also work directly from a shell.
