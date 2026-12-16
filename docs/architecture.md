# Architecture

The table groups related responsibilities. The [subsystem catalog](subsystems.md) lists the files, assumptions and consumer test for each boundary.

| Subsystem | Entry point | Responsibility |
|---|---|---|
| Data sources | `generator/generate.py`, `app/src/datasource/` | Generate synthetic shifts or map input into the warehouse format. The browser and headless tests share the same bundle reader. |
| Contracts | `app/src/contracts/warehouse.ts` | Decode EPCIS observations and warehouse extensions, validate facility records, and normalize event identity, site, time, and location. |
| Replay | `app/src/runtime/load.ts`, `app/src/runtime/playhead.ts` | Accept a dataset source, check replay invariants, and reconstruct warehouse state at a requested time. Flows in `app/src/flows/` own individual event types. The importer and playhead share the stock rules in `app/src/contracts/stock.ts`. |
| Viewer | `app/src/App.tsx`, `app/src/scene/` | Wire the source and replay engine together, present playback controls, and draw the warehouse state. |
| Live transport | `app/src/datasource/LiveSource.ts` | Decode snapshots, history, and stream events for the browser. Resume from the cursor the viewer applied. |
| Live gateway | `gateway/server.ts`, `gateway/store.ts` | Authorize each site request, validate EPCIS intake, and persist receipts, picks, and source progress. |
| Live viewer | `app/src/live/` | Show confirmed activity by pick face, source freshness, and the receipt timeline. |

The replay engine runs headlessly. Contracts have no dependency on replay or the viewer. The AMR generator owns routing and timing decisions, the AMR replay flow applies the recorded events, and the scene projects the resulting robot state. The tests check the allowed import direction.

Equipment instances are configured in the facility and use stable IDs for handoffs and state events. The conveyor's layout path can provide replay motion when the observation contains endpoints only. The renderer consumes the same component geometry and reads older belt layouts through the conveyor renderer. Blender models are registered in a shared asset catalog, and facility model placements reference catalog IDs. [Compose a facility](warehouse-components.md) · [Add a model](asset-authoring.md)

The headless component registry reads each kind and checks its equipment events. The replay loader reuses those validated instances. Flows depend on contracts and shared primitives, and the runtime calls registered flows. The scene batches configured belts by spatial tile and material so nearby equipment can share draws and distant tiles can be culled. [Extension guide](extending-twin.md) · [Scale checks](../verification/README.md#scale)

The live gateway and offline source use the same warehouse profile reader. The gateway’s SQLite journal owns the receipt cursor and latest confirmed pick at each face. The applied cursor drives browser recovery and history. The optional live view shows pick observations and source freshness. [Live pick contract](live-monitoring.md)

## Release artifacts

The Verify Twin workflow builds the static viewer and packages it as `warehouse-replay.zip` after running the replay and browser checks. The archive contains the synthetic examples and a manifest with the Twin source commit and the SHA-256 digest of each file. Serve the extracted directory with a static web server using the [release quick start](../README.md).

`warehouse-live.zip` adds the standalone Node gateway, synthetic feeder, and live wire schemas. Its Chromium checks run against the extracted archive. [Live demo quick start](live-quickstart.md)
