# Warehouse Twin

Warehouse Twin is an open-source framework for building warehouse digital twins. In this developer preview, you can replay warehouse records in 3D, follow a synthetic robot shift and compare simulated changes to parts of a warehouse.

![Warehouse Twin replay showing a warehouse worker and a mobile robot at a picking station during a synthetic shift](docs/images/warehouse-replay.png)

A pick record tells you which bin an item came from and when. It can’t tell you how a worker got there. Twin labels estimated routes separately.

## What qualifies as a digital twin?

The demos simulate warehouse activity. Importing your own records gives you a replay. To build a digital twin of a real warehouse, decide what you need to track, connect a source of observations and measure how often and how closely the model matches the site. Document how you resolve discrepancies. The [live pick demo](docs/live-quickstart.md) shows how to connect a synthetic feed. See [what the replay can tell you](docs/evidence.md) and the [public roadmap](docs/roadmap.md).

## Explore the examples

Select an image to open the full viewer screenshot. All four examples use synthetic data.

<table>
<tr>
<td width="50%" valign="top">

**Warehouse shift**

[![Blue sleeper tractor with a white dry van backed up to a loading dock](docs/images/warehouse-yard.png)](docs/images/warehouse-yard.png)

Follow a trailer from the yard to a dock, then switch to Shipping to see how orders leave the building.

</td>
<td width="50%" valign="top">

**Shuttle storage**

[![Shuttle racks, lifts and conveyors viewed from above](docs/images/shuttle-storage.png)](docs/images/shuttle-storage.png)

Trace a tote from a storage aisle to a worker at the conveyor.

</td>
</tr>
<tr>
<td width="50%" valign="top">

**Robot-assisted picking**

[![Mobile robots and workers in parallel picking aisles](docs/images/robot-aisles.png)](docs/images/robot-aisles.png)

Watch robots carry cartons between workers. Open Cart picking to see the same orders handled with carts.

</td>
<td width="50%" valign="top">

**Sample import**

[![Small warehouse with four rows of shelving and an entry point](docs/images/sample-import.png)](docs/images/sample-import.png)

Replay four recorded picks and check the stock changes against the sample files. No worker routes are recorded.

</td>
</tr>
</table>

## Run the demos

[Run from source](#run-from-source) or choose one ZIP and its matching `.sha256` file from [Releases](https://github.com/crateosai/warehouse-twin/releases).

- **warehouse-replay.zip** includes Warehouse shift, Robot picking and the sample import.
- **warehouse-study.zip** adds Cart picking, Shuttle storage and Robot-assisted picking.

Verify your download with `shasum -a 256 -c warehouse-replay.sha256` or `shasum -a 256 -c warehouse-study.sha256`. Extract the ZIP, then start a local HTTP server with Python 3 from the extracted folder.

```sh
python3 -m http.server 8080 --bind 127.0.0.1
```

Open [the demo](http://127.0.0.1:8080/) in a browser with WebGL 2. Choose robot picking or the conventional warehouse shift. Press Play or scrub the timeline in the 3D viewer.

### Open the guide files offline

The viewer ZIP contains the Help catalog and the demo data. Its
`START-HERE.txt` names the source revision. Download and verify
`source.zip` with `source.sha256` from the same release to get the Markdown
guides and agent instructions linked by Help. Extract it separately and
resolve those paths from the `warehouse-twin/` folder inside that archive.

For contribution checks that read the Git index, use a Git checkout of the
recorded revision.

## Try an import

Choose **Import replay → Try sample files**. Twin loads three synthetic files into the regular importer. Select **Open replay** and press Play. Check that the first pick takes two BLUE units from B-07, leaving 16. [Explore estimated routes and simulations](docs/owner-replay.md#try-different-runs).

## Create your own replay

Choose **Create warehouse**. Start with a floor plan (PDF, PNG, JPG) or an activity export (CSV, XLSX, EPCIS JSON) with timestamps for one shift. If available, add a bin or inventory export, a SKU or order file, photos, or process notes.

Press **?** in the main menu or viewer to find a guide. Choose **Show me** to locate a control or **Copy for my agent** to paste the task and checks into your own tool. The instructions omit your warehouse files and private links. In a checkout, try `npm run -s guide -- list`, then `npm run -s guide -- show warehouse-drop`. Add `--json` for structured output. Agents with access to the running app can read the same catalog at `./help.json` through the page’s `rel="help"` link.

The handoff ZIP includes every selected file. Remove private data and check what your agent sends to its provider before you share the ZIP. The [warehouse twin skill](.agents/skills/build-warehouse-twin/SKILL.md) guides the agent through the files, asks one question at a time, and verifies the result.

Choose **Import replay**, drop the three files in the finished bundle and select **Open replay**. You can also open a mapped events CSV with its matching facility JSON and opening balances. Saved replays stay in this browser. Select a warehouse card under **My warehouses** to reopen a replay, export a ZIP or start a new scenario.

## Run from source

Use Node.js 22.18 or later, Python 3.11, and a browser with WebGL 2. From the repository root:

```sh
npm ci
python3.11 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r generator/requirements.txt
PYTHON=.venv/bin/python npm run prepare:demo
npm run dev
```

The robot simulation can take several minutes. The terminal shows each stage and reports elapsed time every 15 seconds. Once the demos are ready, start the viewer and open the URL printed by Vite.

For a static build, run `npm run build` after preparing the demos. Serve `app/dist` over HTTP without adding a `Content-Encoding` header to the `.json.gz` files. The browser reads those files as compressed data and decompresses them locally.

## Verify a replay offline

After installing the Node dependencies, run `npm run verify:replay` from the source folder. Use the dataset from the source setup or copy the extracted viewer’s `dataset/` directory to `app/public/dataset/` in a fresh checkout of the same revision. The ZIP’s `START-HERE.txt` identifies that revision.

The check validates the conventional shift, then compares a recorded pick, inventory activity and actor positions at five checkpoints. It runs without a network connection, browser or listening socket. It doesn’t exercise the live gateway. CI still runs the [full verification suite](verification/README.md).

## Follow live pick observations

The optional pick feed is off in the standard build. The opt-in live build enables the same 3D warehouse with a reference gateway and synthetic pick feed. It tracks pick confirmations only. [Live demo quick start](docs/live-quickstart.md)

## Import a synthetic pick

Keep the development server running and open a second terminal in the checkout. Import the sample CSV with the facility from the synthetic shift.

```sh
npm run import:csv -- verification/fixtures/pick.csv app/public/dataset/facility.json app/public/dataset/sample-pick
```

Open `/?dataset=sample-pick` on the same server. Select the replay timeline and press the right arrow once. **Last pick** shows `A11E01-L0`.

Move the pick to another bin that stocks the same item, then import it to a new directory.

```sh
moved_pick_csv=$(mktemp)
sed 's/A11E01-L0/A11E01-L1/' verification/fixtures/pick.csv > "$moved_pick_csv"
npm run import:csv -- "$moved_pick_csv" app/public/dataset/facility.json app/public/dataset/moved-sample-pick
```

Open `/?dataset=moved-sample-pick` and repeat the timeline step. **Last pick** now shows `A11E01-L1`. For your own export, supply a facility layout with matching location IDs and follow the [CSV mapping](docs/data-contract.md#csv-import). A pick record establishes the bin and event time. Viewing motion requires motion events in the bundle.

## Warehouse entity library

Some entries are visual models. Check the [component contracts](docs/warehouse-components.md) for supported behavior before choosing equipment for a simulation.

| Family | Available in Twin |
|---|---|
| Facility and storage | Building outlines, zones, dock doors, yard slots, racks, bins, and staging areas |
| Workstations | Receiving and packing areas, benches, AMR handoff stations, and sort lanes in the robotic demo |
| Transport equipment | Configurable conveyors and sorters, AMRs, forklifts, reach trucks, pallet jacks, order pickers, tractors, and trailers |
| People and freight | Warehouse workers, pallets, cases, cartons, and totes |
| Blender models | Warehouse worker, OP-24 order picker, four-way pallet, autonomous mobile robot, barcode scan stand, and articulated tractor and trailer in the [model catalog](app/public/models/library.json) |

[Compose a facility](docs/warehouse-components.md) or [add a Blender model](docs/asset-authoring.md). The [agent instructions](AGENTS.md) work with Codex, Claude Code, and other coding agents that can read the checkout.

## Work with the code

- [Subsystems and release artifacts](docs/architecture.md)
- [Find the owner, inputs, outputs and tests for a subsystem](docs/subsystems.md)
- [Read an exported ZIP and build a downstream integration](docs/data-exchange.md)
- [EPCIS profile, facility spec, and CSV mapping](docs/data-contract.md)
- [Labor standards for generated study days](docs/labor-standards.md)
- [Model and dependency provenance](docs/asset-provenance.md)
- [Repeatable browser and replay checks](verification/README.md)
- [Contribution guide](CONTRIBUTING.md)
- [Extension guide](docs/extending-twin.md)
- [Roadmap](docs/roadmap.md)

## License

The project code, synthetic warehouse datasets, and original demo models use [Apache 2.0](LICENSE). The [project notice](NOTICE) and [asset provenance](docs/asset-provenance.md) describe what ships.

## Help shape Warehouse Twin

[Propose a use case](https://github.com/crateosai/warehouse-twin/discussions/categories/ideas), [report a bug](https://github.com/crateosai/warehouse-twin/issues/new/choose) or [contribute a change](CONTRIBUTING.md). See [how maintainers decide](GOVERNANCE.md) and [what changed in each release](CHANGELOG.md).
