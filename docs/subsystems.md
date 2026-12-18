# Subsystem contracts

Run `npm run -s subsystems -- stock` for one contract or add `--json` for a coding agent. Run `npm run verify:subsystems` after [setup](../README.md#run-from-source) to check the catalog and run the consumer tests. See [how to contribute](../CONTRIBUTING.md#subsystem-contracts).

Each entry describes a boundary that another part of Twin or an external tool consumes. A directory owns its direct files. An explicit file takes precedence. List subdirectories separately. The check identifies a test by repository path and exact test title. A test covers one example of the contract. Review the assumptions and failure cases when changing behavior.

## generation

- **Owns** `generator/` `generator/flows/` `generator/profiles/` `generator/studies/`
- **Input** Seed, site profile, shift calendar and demand
- **Output** Synthetic master records, timed events and handling tasks
- **Consumer** Demo and study bundle writers
- **Assumptions** A generated shift describes the selected model and seed.
- **Failure** Reject inconsistent trailer, door and SKU references before export. Stop a day that can no longer close and name the tasks left waiting.
- **Check** `generator/tests/test_master_records.py#test_generated_day_writes_its_asns`

## routing

- **Owns** `generator/routing.py` `generator/traffic.py`
- **Input** Walkable paths, travel speeds and occupied intervals
- **Output** Timed paths with explicit waits
- **Consumer** Picking and transport simulation
- **Assumptions** Travel times depend on the configured lane capacities.
- **Failure** Refuse a timeline that requires impossible travel.
- **Check** `generator/tests/test_traffic.py#test_head_on_in_a_narrow_corridor_one_of_them_waits`

## labor-standards

- **Owns** `generator/standards_file.py` `generator/labor-standards/`
- **Input** A named file of element times in seconds and handling times in milliseconds
- **Output** Policy standards and handling times, with the file name and a digest of its values in `meta.standardsFile`
- **Consumer** Generated days and readers comparing two runs
- **Assumptions** Each value is read in the unit its field name ends in. The shipped values are synthetic.
- **Failure** Reject conflicting units, duplicate keys, unknown fields, negative values and reversed ranges before writing output.
- **Check** `generator/tests/test_standards_file.py#test_a_generated_day_runs_on_the_file_and_says_so`

## demo-bundles

- **Owns** `generator/fixtures/seed-42/` `scripts/prepare-demo.mjs` `scripts/prepare-study-replay.mjs`
- **Input** Synthetic shift files and the facility layout
- **Output** Versioned facility, EPCIS and handling files
- **Consumer** Static replay loader
- **Assumptions** The pinned seed fixes event identity, counts and geometry.
- **Failure** Fail parity when the representative pick or replay checkpoints drift.
- **Check** `tests/standalone-parity.test.ts#matches the recorded pick, totals, and actor position in a headless run`

## warehouse-contract

- **Owns** `app/src/contracts/` `schemas/facility.schema.json` `scripts/verify-schemas.py`
- **Input** Facility, EPCIS profile and handling records
- **Output** Validated local IDs, times and typed observations
- **Consumer** Importers, replay and live gateway
- **Assumptions** Identifiers stay scoped to their source. Times use UTC epoch milliseconds internally.
- **Failure** Reject incompatible versions, duplicates and unresolved references.
- **Check** `tests/warehouse-contract.test.ts#round-trips mapped EPCIS identifiers without changing the local pick or its event ID`

## ingestion

- **Owns** `app/src/datasource/` `scripts/import-csv.mjs` `scripts/verify-replay-bundle.mjs`
- **Input** Mapped CSV plus facility, or a bundle with identity or gzip encoding
- **Output** A validated dataset and preserved source attributes
- **Consumer** Replay loader and saved warehouse library
- **Assumptions** Pick quantities count the lowest pickable unit. Extra columns carry context.
- **Failure** Stop on ambiguous units, malformed timestamps, conflicting attributes or contradictory mapped values.
- **Check** `tests/master-records.test.ts#imports the records example and keeps every attribute it does not read`

## handoff

- **Owns** `app/src/datasource/agent-handoff.ts` `scripts/build-handoff.mjs`
- **Input** Owner-selected files, then a reviewed mapping bound to the archive digest
- **Output** An indexed source ZIP and, after review, a replay bundle
- **Consumer** External coding agent and warehouse owner
- **Assumptions** The agent confirms scope and scale. Source files are data.
- **Failure** Reject unreviewed mappings and oversized handoffs.
- **Check** `tests/handoff-contract.test.ts#preserves distinct input bytes under colliding file names and rejects an unreviewed archive`

## stock

- **Owns** `app/src/contracts/stock.ts` `scripts/read-stock.mjs` `scripts/verify-stock-output.py` `schemas/stock-balance.schema.json`
- **Input** Opening counts and stock movements for one site, bin and SKU
- **Output** Versioned JSON with opening and closing units, replay window, mode and provenance
- **Consumer** Downstream reports and stock reconciliation
- **Assumptions** Balances combine lots and statuses. A missing opening count is unknown.
- **Failure** Return a nonzero exit code and no balance when stock is unconfirmed.
- **Check** `tests/master-records.test.ts#reads the exported ZIP as a downstream consumer and rejects missing balances`

## layout

- **Owns** `app/src/config/` `app/src/contracts/dimensions.ts`
- **Input** Facility dimensions, storage footprints and location IDs
- **Output** Camera anchors, zones and bounded storage sections in metres
- **Consumer** Viewer and dimension review
- **Assumptions** Inferred bays subdivide a footprint without inventing source IDs.
- **Failure** Flag unsupported dimensions and reject invalid geometry.
- **Check** `tests/storage-dimensions.test.ts#keeps every inferred bay inside its parent footprint in either orientation`

## equipment

- **Owns** `app/src/contracts/component.ts` `app/src/contracts/component-registry.ts` `app/src/contracts/equipment.ts` `app/src/contracts/conveyor.ts` `app/src/contracts/belt-path.ts` `app/src/flows/equipment.ts` `app/src/scene/conveyor.ts`
- **Input** Component IDs, configuration and typed handoff locations
- **Output** Validated equipment state and motion paths
- **Consumer** Replay and equipment renderer
- **Assumptions** Measured interior paths take precedence over inferred belt motion.
- **Failure** Reject duplicate ownership or a disconnected handoff.
- **Check** `tests/conveyor-components.test.ts#moves the downstream handoff and reports a broken connection by component and location`

## sorting

- **Owns** `app/src/contracts/sorter.ts` `app/src/flows/sorter.ts`
- **Input** Sort observations and registered branches
- **Output** Divert decisions tied to a downstream location
- **Consumer** Outbound replay
- **Assumptions** Each branch has a configured destination.
- **Failure** Reject a divert to the wrong destination or an unknown branch.
- **Check** `tests/sorter-component.test.ts#rejects an unknown branch or a divert reported at the wrong downstream location`

## shuttle-storage

- **Owns** `app/src/contracts/shuttle-geometry.ts` `app/src/contracts/shuttle-state.ts` `app/src/contracts/shuttle-storage.ts` `app/src/flows/shuttle-storage.ts` `app/src/runtime/shuttle-motion.ts` `app/src/scene/shuttle-storage.ts`
- **Input** Bank geometry, opening tote positions, trips and station assignments
- **Output** Tote occupancy and operator state at replay time
- **Consumer** Storage renderer and replay inspector
- **Assumptions** One position holds one tote. Operator assignments have time bounds. Moving totes keep the bank’s dimensions and orientation on side transfers.
- **Failure** Reject occupied destinations and overlapping assignments.
- **Check** `tests/shuttle-clearance.test.ts#keeps bank totes clear of transfer decks through turns and side entries`

## robot-picking

- **Owns** `app/src/flows/amr.ts` `app/src/runtime/robot.ts` `generator/flows/amr.py`
- **Input** Robot assignments, picks, carton IDs and station visits
- **Output** Robot missions and carton handoffs
- **Consumer** Actor cards and outbound replay
- **Assumptions** Robot trips follow the generated routing policy. On a store day an order fills several cartons, a split line confirms in parts and each station keeps its own inductor. Where `policy.amr.cells` is set, each zone associate keeps a cell of neighboring bays and is called once the robot stands at its bay.
- **Failure** Flag cartons left aboard after their handoff.
- **Check** `generator/tests/test_amr.py#test_every_carton_rides_the_belt_run_by_run`

## flows

- **Owns** `app/src/flows/`
- **Input** A normalized event, prior state and facility context
- **Output** Inventory, task and actor state changes owned by one flow per event type
- **Consumer** Headless replay reducer
- **Assumptions** Each event type has one handler. Shared logic lives outside sibling flows.
- **Failure** Reject missing or competing owners.
- **Check** `tests/subsystems.test.ts#assigns every event to one replay flow and rejects competing registrations`

## replay

- **Owns** `app/src/runtime/` `app/src/engine.ts`
- **Input** Validated event stream, opening state and requested time
- **Output** Reconstructed world state and indexed checkpoints
- **Consumer** Viewer, analytics and headless readers
- **Assumptions** Replay uses event order and the same fold for forward and reverse seeking.
- **Failure** Refuse a layout hash mismatch or an invalid event stream.
- **Check** `tests/runtime.test.ts#incremental playhead agrees with snapshot fold at random times`

## carton-transfer

- **Owns** `app/src/runtime/carton-transfer.ts`
- **Input** A modeled close task, assigned worker, carton and timed belt trip
- **Output** Render poses for lifting, carrying and releasing the carton
- **Consumer** Worker and carton meshes
- **Assumptions** The gesture estimates the final part of closing.
- **Failure** Leave unmarked or mismatched records without a transfer pose.
- **Check** `tests/carton-transfer.test.ts#uses the trip starting at close even when the carton rides another belt later`

## analysis

- **Owns** `app/src/runtime/findings.ts` `app/src/runtime/metrics.ts` `app/src/runtime/overlays.ts` `app/src/runtime/service-levels.ts` `app/src/ui/Legend.tsx` `app/src/ui/IssueTour.tsx` `app/src/ui/WavePanel.tsx`
- **Input** Time-bounded observations, handling tasks and mapped locations
- **Output** Counts, queue evidence and overlay values with coverage limits
- **Consumer** Operators reviewing a replay
- **Assumptions** A concentration of picks alone cannot establish a queue. Samples include only events through the sample time.
- **Failure** Disable unsupported analyses and distinguish missing evidence from zero.
- **Check** `tests/metrics-window.test.ts#never reports a future pick and includes the partial final minute`

## studies

- **Owns** `app/src/runtime/studies/` `app/src/runtime/handoffs.ts` `app/src/ui/study-library.ts` `app/src/ui/LineEditor.tsx` `app/src/ui/ScenarioStudy.tsx` `app/src/scene/study-layer.ts`
- **Input** Configured study modules, compatible load types and scenario settings
- **Output** Simulated operations, completion counts and timed equipment states
- **Consumer** Scenario comparison and study renderer
- **Assumptions** Only matched inputs isolate a single change. Load conversion requires an explicit operation.
- **Failure** Reject incompatible handoffs and preserve load identity through conversion.
- **Check** `tests/pallet-wrapper.test.ts#arbitrates shared capacity, preserves identities and requires explicit conversions`

## packing

- **Owns** `app/src/runtime/packing-study.ts` `app/src/runtime/studies/packing.study.ts`
- **Input** Confirmed picks, carton closures, release intervals and station capacity
- **Output** Simulated queue waits and orders packed by shift end
- **Consumer** Packing comparison
- **Assumptions** Missing handling durations use 90 seconds per carton. A day without packing has a modeled baseline.
- **Failure** Label missing pack observations and exclude unfinished orders from completions.
- **Check** `tests/packing-study.test.ts#limits packing to staffed stations and counts only completions in the shift`

## library

- **Owns** `app/src/library/` `app/src/ui/WarehouseLibrary.tsx` `app/src/ui/SavedReplay.tsx` `app/src/ui/ReplayDrop.tsx` `app/src/examples/osprey/`
- **Input** Validated files and a local replay identity
- **Output** Saved runs and portable ZIP exports
- **Consumer** Warehouse owner and independent bundle consumers
- **Assumptions** Browser storage belongs to the local profile. Exported files can contain private attributes.
- **Failure** Report storage or import failures before claiming a saved run.
- **Check** `tests/master-records.test.ts#keeps every attribute through import, export and scenarios`

## variants

- **Owns** `app/src/runtime/replay-variants.ts` `app/src/runtime/warehouse-routes.ts` `app/src/contracts/replay-mode.ts`
- **Input** Base replay and worker, robot or synthetic pick settings
- **Output** New replay with mode, source identity and modeled movement
- **Consumer** Library and scenario viewer
- **Assumptions** Estimated routes keep the source picks. Modeled timestamps stay modeled. Without grounding metadata, imported layouts and timestamps default to modeled. Simulated demand replaces the source stock and orders.
- **Failure** Reject impossible timing and unsupported reconstruction inputs.
- **Check** `tests/warehouse-library.test.ts#preserves source pick identities, balances, timestamps and layout while reconstructing workers`

## viewer

- **Owns** `app/index.html` `app/postcss.config.js` `app/tailwind.config.js` `app/vite.config.ts` `app/src/App.tsx` `app/src/bootstrap.ts` `app/src/main.tsx` `app/src/store.ts` `app/src/index.css` `app/src/styles/` `app/src/ui/` `app/src/ui/media/`
- **Input** Loaded scene, selected time, theme and supported controls
- **Output** Playback controls, selection details and context for the current frame
- **Consumer** Warehouse operators
- **Assumptions** Cards describe the selected actor at the playhead time.
- **Failure** Show unavailable data explicitly and keep unsupported controls disabled.
- **Check** `tests/amr-cards.test.ts#a robot's card says its mission, the cartons aboard and the lines picked into them`

## scene

- **Owns** `app/src/scene/` `app/src/scene/dressing/`
- **Input** Site layout, world state, camera and palette
- **Output** 3D warehouse meshes, animated actors and overlay geometry
- **Consumer** Replay viewer and saved previews
- **Assumptions** Shared equipment uses batched geometry. Draw counts depend on the workload.
- **Failure** Fail the scale check when draw batches or checkpoint counts exceed the fixture budget.
- **Check** `tests/scale.test.ts#batches a thousand equipment instances and bounds replay checkpoints`

## assets

- **Owns** `app/public/models/` `app/src/contracts/asset-library.ts` `app/src/scene/models.ts` `scripts/build-pallet.py` `scripts/build-amr-model.py` `scripts/build-highway-rig.py` `scripts/build-scan-stand.py` `scripts/export-amr-model.py` `scripts/export-asset.py` `scripts/verify_assets.py`
- **Input** Registered model IDs, GLB files, placements and dimensions in metres
- **Output** Validated meshes with known axes and dimensions
- **Consumer** Scene and release packager
- **Assumptions** Geometry describes appearance. Behavior comes from the equipment module.
- **Failure** Reject unknown model IDs or dimensions outside the declared envelope.
- **Check** `tests/storage-dimensions.test.ts#checks every registered GLB against its authored XYZ envelope in metres`

## live-transport

- **Owns** `app/src/contracts/live.ts` `app/src/datasource/LiveSource.ts` `schemas/live-v1.schema.json` `schemas/fixtures/` `scripts/verify-live-schema.py`
- **Input** Site snapshots, receipt history and server-sent events
- **Output** Decoded observations and a cursor for the last applied receipt
- **Consumer** Live session
- **Assumptions** Transport order follows receipt sequence. Observation time may differ.
- **Failure** Reject gaps and incomplete frames without advancing the applied cursor.
- **Check** `tests/live-viewer.test.ts#uses the applied cursor and joins split SSE and multiline data without applying an unfinished frame`

## live-gateway

- **Owns** `gateway/`
- **Input** Authorized site requests, EPCIS observations and source progress
- **Output** Durable receipts, snapshots, history and an ordered stream
- **Consumer** Live transport and authorized source adapters
- **Assumptions** One site owns each cursor. Persistence uses the gateway journal.
- **Failure** Reject unauthorized requests and preserve retry dispositions after restart.
- **Check** `tests/live-gateway.test.ts#commits source progress and retry dispositions atomically across restarts`

## live-viewer

- **Owns** `app/src/live/` `app/src/scene/livePicks.ts` `app/src/scene/liveComposition.ts`
- **Input** Applied receipt state, pick faces, history cut and freshness
- **Output** Confirmed pick markers, source status and timeline selection
- **Consumer** Live monitoring users
- **Assumptions** Pick observations supply no worker track. History can be incomplete.
- **Failure** Recover gaps before resuming and clear protected state on lost authorization.
- **Check** `tests/live-scene.test.ts#updates markers immediately when a user seeks or returns to live`

## guidance

- **Owns** `app/src/help.ts` `app/src/ui/help/` `scripts/guide.mjs`
- **Input** Task query, screen and shared guide definitions
- **Output** Matching Help steps and JSON agent briefs
- **Consumer** Operators and external coding agents
- **Assumptions** Guidance lists evidence to obtain. It carries no uploaded files.
- **Failure** Return no matches for an unknown task and flag missing resources.
- **Check** `tests/help.test.ts#publishes the same tasks, evidence checks and resources to agents and the UI`

## extension-tools

- **Owns** `scripts/scaffold-component.mjs`
- **Input** A component name and fresh destination
- **Output** A runnable component scaffold
- **Consumer** Equipment contributors and coding agents
- **Assumptions** An existing module should be configured before creating a new kind.
- **Failure** Refuse to overwrite an existing destination.
- **Check** `tests/extension-tools.test.ts#scaffolds a runnable component and preserves an existing output directory`

## release

- **Owns** `scripts/package-replay.py` `scripts/verify_release.py`
- **Input** Clean revision, built viewer, allowed assets and selected optional bundles
- **Output** ZIP with a source revision and SHA-256 digest for each member
- **Consumer** Release reviewers and downstream installers
- **Assumptions** File hashes detect changes relative to the manifest. They do not authenticate the publisher.
- **Failure** Reject missing, altered, duplicate or undeclared files.
- **Check** `tests/test_subsystems.py#test_release_consumer_checks_files_and_revision`

## contribution

- **Owns** `scripts/check-pr-evidence.mjs` `scripts/subsystems.py`
- **Input** Subsystem declarations, owned source paths, PR evidence and fresh test results
- **Output** Ownership map and pass or failure for each declared consumer check
- **Consumer** Contributors, reviewers and CI
- **Assumptions** Tests establish the named behavior for their fixtures. Reviewers assess relevance.
- **Failure** Reject missing declarations, ambiguous ownership or skipped proofs.
- **Check** `tests/test_subsystems.py#test_missing_or_skipped_consumer_fails`

## release-management

- **Owns** `scripts/version.py` `scripts/release.py`
- **Input** Approved version change, release notes and successful main workflow IDs
- **Output** Version proposal or checked source and viewer archives with checksums
- **Consumer** Release manager
- **Assumptions** Release approval and publishing are separate human actions.
- **Failure** Reject wrong revisions, fork artifacts, stale identifiers or mismatched files.
- **Check** `tests/test_maintainer.py#test_rejects_untrusted_runs`

## publication

- **Owns** `scripts/publication.py` `scripts/public_ci.py`
- **Input** Staged Git files and hashes for models, images, data and dependency inputs
- **Output** File counts and a process exit status
- **Consumer** Contributors, release reviewers and CI
- **Assumptions** A reviewer checks the provenance of each new digest.
- **Failure** Reject unknown media, unreviewed inputs and sensitive patterns.
- **Check** `tests/test_publication.py#test_rejects_changed_input`
