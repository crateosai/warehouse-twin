# Warehouse replay verification

CI runs `npm run verify:subsystems` for every PR. For the [short documentation review](../CONTRIBUTING.md#definition-of-done-for-every-pull-request), check the affected text, links or commands locally. For other changes, run the suite locally after [setup](../CONTRIBUTING.md#making-a-change). If a named check fails, look up its ID in the [catalog](../docs/subsystems.md). Confirm that the consumer can still read the result before changing a test name or expected value.

If you cannot bind a local socket, run the [offline replay check](../README.md#verify-a-replay-offline) and report its scope. Keep gateway and browser results separate. The full subsystem gate still applies.

The seed-42 baseline records the synthetic input hashes, five replay checkpoints, and a representative pick. Use the headless check for replay state and the browser check for visible behavior.

## Check My warehouses

Run `node verification/warehouse-library.mjs http://127.0.0.1:8812/ /tmp/library-evidence` against the preview. Chromium opens **Import replay → Try sample files**, checks the first stock change at B-07 and verifies the three small warehouse modes, rendered movement, theme persistence, saved runs, ZIP export and reopening without saving.

## Check carried records

The [synthetic records example](fixtures/master-records/facility.json) carries item, order and location attributes, an ASN, a truck schedule, an extra master block and lot detail behind the opening counts. Its CSV has three extra columns. Import and check it into a new directory.

```sh
npm run import:csv -- verification/fixtures/master-records/events.csv verification/fixtures/master-records/facility.json /tmp/records-bundle
npm run verify:bundle -- /tmp/records-bundle
```

`tests/master-records.test.ts` checks that import, ZIP export and both scenario modes keep every attribute. It holds a negative example for each rule, including detail that does not add up, an ASN line with an unknown SKU and an ASN on an outbound trailer.

## Round-trip a warehouse handoff

Run `npm run verify:handoff -- http://127.0.0.1:8812/ /tmp/new-evidence-directory` with a new directory and the preview URL. Chromium drops a synthetic plan, a WMS export and site notes on the landing page. The test reads the downloaded ZIP, applies a previously reviewed mapping, and opens the generated bundle through the file picker. It checks four bin positions, every stock change and a backward seek. A changed ZIP, missing decision, mismatched scale or unmapped bin must fail before output.

The test reuses the Small picking warehouse interview decision. To evaluate a coding agent's visual reasoning and interview, give it a different plan without the answer key and follow the [owner replay guide](../docs/owner-replay.md).

## Verify a simulation extension

Run `npm run verify:composition` for the isolated discovery build, subsystem boundaries and two synthetic layouts. In the 110-second fixture, two pallets arrive together. The baseline wrapper completes both, and the transfer table finishes one. Increasing the speed from 12 to 16 rpm lets the table finish both. A worker and a carton in the same input must create no extra requests.

With the demo server running and Chromium installed, run `node verification/pallet-wrapper.mjs http://127.0.0.1:8812/ wrapper.png`. The browser check connects two machines, edits both configurations, checks the combined effect and confirms that the renderer draws the wrapper. It exercises the inspector and queue overlay, then checks that exiting removes the simulated labels. The screenshot uses the synthetic robot demo. See the [equipment guide](../docs/extending-twin.md#simulate-a-line) for model assumptions.

## Review a packing scenario

Open a demo, select **What-if**, duplicate **Extra station**, and change its release interval. Run the comparison and choose **View replay** in the new column. The camera, overlay, and clock stay on the source replay. The simulated station labels and counts follow the replay clock. Open **What-if** again to compare another run. Scenario edits last for the current page session.

The model includes orders with a completed pick and a linked cartonization at a known station. It sends one job per order to a shared queue after the final pick. A minimum interval controls release to the first available staffed station. Each job uses the sum of carton handling times, assuming 90 seconds for each missing duration. The assumed baseline uses up to two stations and a 60-second interval. The 90th percentiles cover orders packed by shift end. Waiting includes release delay. Changing the packing settings does not recalculate upstream movement or shipping.

**Compose** uses material transfers to identify input and output locations. A compatible connection can be saved in a JSON draft for review. The draft stays separate from the replay configuration.

Run the desktop and mobile checks against a built viewer with both default datasets. Append `amr shift shuttle cart robots` to exercise a build prepared with the study datasets.

```sh
node verification/workbench.mjs http://127.0.0.1:8812/
```


## Check replay state

Prepare the synthetic datasets with the [source quick start](../README.md#run-from-source). From the repo root, write observations from the current checkout and compare them with the recorded baseline.

```sh
TWIN_OBSERVATIONS=/tmp/twin-observations.json npm test -- tests/standalone-parity.test.ts
node verification/check-replay.mjs /tmp/twin-observations.json
```

## Drive the browser

After preparing the synthetic datasets, build the viewer and copy it to a scratch directory for the browser fixtures. Run from the repo root.

```sh
npm run build
preview=$(mktemp -d)
cp -R app/dist/. "$preview/"
node verification/prepare-contract-cases.mjs "$preview"
node verification/prepare-component-cases.mjs "$preview"
npm run import:csv -- verification/fixtures/pick.csv "$preview/dataset/facility.json" "$preview/dataset/csv-pick"
python3.11 -m http.server 8812 --bind 127.0.0.1 --directory "$preview"
```

From a second terminal, install Chromium and run the journeys. Choose a fresh evidence directory for each run.

```sh
npm ci --prefix verification
npm exec --prefix verification -- playwright install chromium
npm --prefix verification run browser -- 'http://127.0.0.1:8812/?fidelity=simple' evidence/standalone --milestone
```

The journeys check playback, five-minute scrubbing, the surge-window jump, and the Shipping camera. They also check a pick moved to `A11E01-L1`, rejected inputs, the CSV evidence panel, and the 27-robot fleet. The evidence directory contains screenshots, observations, and a Playwright trace. Simple mode supports software-rendered WebGL. Use the default mode as well when changing lighting or visual detail.

The component cases use the same configured conveyor and scan stand in a conventional warehouse and an AMR-assisted warehouse. The browser checks for the registered Blender model, then seeks through a fault, recovery, and return to the fault. The headless suite checks the carton handoff along the configured path.

The sorter cases use a shared component with two different upstream handoffs. Headless checks compare the replay and reject unknown branches and mismatched handoffs. The browser captures both rendered layouts and the Three.js draw-call counters for its last render pass.

## Check the shuttle study replay

From the repo root, regenerate the three seed-42 study buildings and check that all three complete the same order book. Prepare the standard demos and Chromium as described above. Build with the study flag to include the three additional layouts, then verify their landing-page links.

The browser saves viewport screenshots for warehouse overviews. The four handoff PNGs show the settled WebGL canvas without controls. The study check enables drawing buffer preservation only for the shuttle capture, rejects blank handoff frames and stops packaging if a required image fails after three attempts.

```sh
study=$(mktemp -d)
bash verification/build-study-replay-pair.sh "$study"
mkdir -p app/public/dataset/{shuttle,cart,robots}
cp "$study/replay-asrs/"* app/public/dataset/shuttle/
cp "$study/replay-cart/"* app/public/dataset/cart/
cp "$study/replay-robots/"* app/public/dataset/robots/
VITE_TWIN_ENABLE_STUDY=true npm run build
# Capture the worker carrying, lowering and releasing a carton on the takeaway belt.
node verification/verify-shuttle-scene.mjs app/dist "$study/browser"
```

The browser checks opening tote occupancy, seeks into working machinery, and rewinds to the same opening state. It opens the cart warehouse separately and checks that the cart and truck models render. It then opens the robot warehouse and checks that robots and trucks render and that no pick cart does. It records the counts, draw calls, and a Playwright trace. Screenshot capture is best effort on hosted runners.

Add the `paired-study` label to a study pull request to run the same checks for seeds 42 through 51. To reproduce one seed locally, pass the seed as the second argument to `verification/build-study-replay-pair.sh`. The check compares the books, completed lines, and scheduled departures of the shuttle, cart and robot buildings. Results describe the synthetic runs and make no estimate of site savings.

## Scale

Run `npm run verify:scale` after preparing the synthetic datasets. The test folds 200,000 observations across 1,024 equipment instances and checks the scene's spatial batches. It enforces at most 257 checkpoints, at most 64 equipment batches for this workload, and shared unit-box geometry. Load time, scene construction time, and seek latency are reported in milliseconds and depend on the machine. These figures do not measure GPU frame rate.

CI includes the JSON report with its browser evidence. Set `TWIN_SCALE_REPORT` to a file path to preserve a local report. The equipment panel reports the total and shows up to six observations, with faults first.

For a browser measurement, add `renderMetrics=1` to the Twin URL. The canvas exposes `data-draw-calls` and `data-equipment-batches` for the verification harness. Compare runs at the same viewport and fidelity. Include both the workload and client in any performance claim.

For the 200,000-event workload in Chromium, prepare the scale dataset in the scratch copy used by the browser instructions. The profile opens that dataset and records load and seek times with a screenshot.

```sh
node verification/prepare-scale.mjs "$preview"
npm --prefix verification run profile:scale -- http://127.0.0.1:8812/ evidence/scale
```

## Live pick observations

Run the gateway with the seed-42 facility and a fresh SQLite database. Give the verification process the gateway's `TWIN_LIVE_READER_TOKEN` and `TWIN_LIVE_PRODUCER_TOKEN`. Set `TWIN_LIVE_STALE_AFTER_MS` on the gateway to 5,000 for the browser journey so the source goes stale within the test window. The synthetic feeder and browser journey both write to the gateway, so run each against its own database.

```sh
npm ci --prefix verification
npm exec --prefix verification -- playwright install chromium
npm --prefix verification run live:fixtures
node verification/feed-live.mjs http://127.0.0.1:8787/ app/public/dataset/facility.json
npm --prefix verification run live:browser -- http://127.0.0.1:8787/ app/public/dataset/facility.json evidence/live
```

The feeder logs its run ID and start time. Restart it with the original `--run-id`, `--start`, `--rate`, and `--faces` plus `--resume` to continue after the gateway's last committed source token. The independent [ledger fixture](fixtures/live-warehouse-ledger.json) uses a different source format. The fixture test checks its mapping into the Twin EPCIS profile, and the browser journey submits the mapped pick through live ingestion.

The crash check runs disposable gateway processes and SQLite state. It stops the process before commit, after commit and before HTTP acknowledgement, and after acknowledgement. It then restarts against the same database and checks the durable source cursor, exact retry receipts, and the journal.

```sh
npm run build:gateway
node verification/live-crash.mjs .local/live-gateway/main.js app/public/dataset/facility.json evidence/live-crash
```

Add `--slow-reader` to pause a real TCP client until the gateway reaches its normal queue limit. The report records the queue high-water mark, retained events, and the sequence delivered when the client resumes from its last applied cursor.

Use a fresh database and the gateway's default 30-minute retention for the reference profile. Run the browser and gateway on the same machine. Set `TWIN_LIVE_GATEWAY_PID` to the gateway process ID and `TWIN_LIVE_STATE` to its SQLite path to record process RSS and database file sizes.

```sh
npm --prefix verification run profile:live -- http://127.0.0.1:8787/ app/public/dataset/facility.json evidence/live-profile
```

The reference profile runs at 10 events/s for one hour, plus a 60-second burst at 50 events/s. Every seventh record includes synthetic metadata to reach the 4 KiB input size. Five separate Chromium processes each observe a different pick face out of the 100 receiving events. The workload starts after each browser renders its final camera focus. The report measures gateway receipt to visible inspector updates after two animation frames and counts how many expected updates each inspector displayed. The applied cursor and event count check that each browser consumed the entire stream. The report also captures synthetic source delay, burst latency, resource samples, and a screenshot. To check the harness quickly, add `--steady-seconds 20 --burst-seconds 1`. This produces an abbreviated profile.

## Check claims and limits

Run `npm test -- tests/evidence.test.ts tests/pr-evidence.test.ts` for source labels, stock, elapsed time, alerts and PR evidence. The handoff and warehouse library journeys also exercise a pick of 1,000 against 18 units through the builder, raw bundle, ZIP and CSV. Expect a 982-unit discrepancy before the viewer opens. Repeat with valid inputs and verify the balance after rewinding. Follow the [PR requirements](../CONTRIBUTING.md#definition-of-done-for-every-pull-request) for every change.

## Combined demo integrity

Every pull request builds the proposed merge with current main. The warehouse job checks the seeded replay, inventory, CSV imports, the live package, model files and browser journeys. The study job generates the shuttle, cart and robot comparisons and checks carry, release and rewind. The required `demo-integrity` check fails if either suite fails, skips or reports a revision other than the proposed merge. The optional ten-seed comparison still uses the paired-study label.

For a local browser check, serve the standard build on loopback and run `node verification/demo-frames.mjs http://127.0.0.1:8812/ /tmp/demo-frames`. Inspect yard, overview, density and traffic in the warehouse browser evidence. Compare them with the robot and shuttle screenshots. A changed frame establishes that the display changed. A reviewer still needs to check placement and appearance.

Merge one PR at a time. Refresh later branches against the updated main, rerun checks and obtain fresh review. When import changes interact, try quoted blanks, explicit zero and conflicting JSON values together. Confirm accepted quantities in the stock reader and that rejected input leaves no bundle.
