# Read and extend Twin data

A reporting tool can use a replay ZIP without opening the viewer. For example, a warehouse analyst might ask how many BLUE units remained in bin B-07 at the end of the replay.

## Read a balance

After [installing the dependencies](../README.md#run-from-source), run the synthetic example from the repository root.

```sh
sample=verification/fixtures/master-records
out=$(mktemp -d)
npm run import:csv -- "$sample/events.csv" "$sample/facility.json" "$out/replay"
npm run verify:bundle -- "$out/replay"
npm run -s read:stock -- "$out/replay" B-07 BLUE
```

For a saved warehouse, choose **Export ZIP** in **My warehouses** and pass that file directly.

```sh
# For ZIPs larger than 256 MiB, verify the extracted directory instead.
npm run verify:bundle -- warehouse.zip
npm run -s read:stock -- warehouse.zip B-07 BLUE
```

The synthetic KESTREL example opens with 18 units and records a pick of two. The closing count is 16. This is a replay balance. A physical count would require separate evidence.

The command writes one [stock balance JSON object](../schemas/stock-balance.schema.json) to stdout. A failed validation, unknown item or missing opening count produces a diagnostic on stderr and a nonzero exit code. Treat missing stock as unknown. An explicit zero is a valid count.

| Field | Meaning |
| --- | --- |
| `version` | Stock output version, currently `1.0.0`. Check compatibility before reading. |
| `site`, `location`, `sku` | Identifiers from the facility. Keep strings intact, including leading zeroes. |
| `opening`, `closing`, `unit` | Counts in the SKU’s lowest pickable unit across the full replay. The balance combines lots and statuses. |
| `windowStart`, `windowEnd` | UTC epoch milliseconds for the replay window. |
| `datasetId`, `sourceKind`, `inventoryOrigin` | Source identity, how it entered Twin and where the inventory came from. Missing metadata is null. Imported files can contain synthetic stock. |
| `mode` | `recorded`, `reconstructed` or `synthetic`. Keep this with each result when comparing runs. |

### Read the result from a script

Use `-s` to keep npm quiet. Check the lookup status before reading the
balance so callers can distinguish a failed lookup from a valid zero.

```sh
balance=$(npm run -s read:stock -- "$out/replay" B-07 BLUE) || exit "$?"
printf '%s\n' "$balance" | jq -e '{site, location, sku, opening, closing, windowEnd, mode}'
```

Keep the replay window and mode with the count. A closing balance is valid
for the reported replay window.

## Choose what to export

Use the [replay bundle](data-contract.md) to exchange the underlying facility, EPCIS events and handling records. The ZIP contains the saved bundle files. CSV import maps rows into events, so the original CSV is absent. Check extra columns and company records for private data before sharing any export.

| Operation | What happens to the source |
| --- | --- |
| Save and export a replay | Keeps the saved files, including extra attributes. The ZIP can be reopened with **Import replay**. |
| Estimate routes | Keeps original pick events and their identifiers. Generates routes and replaces resource assignments. Requires unassigned picks without recorded movements or handling tasks. |
| Simulate picks | Keeps the layout and location attributes. Uses generated items, picks, resources and inventory. Clears orders, loads and trailers, omits inventory detail, ASNs and truck schedules, and drops source event identifiers. |

Retained attributes can describe the original business context even when a scenario changes the work. Only use a field in a calculation if its model defines how it applies.

## Choose a replay or a simulated day

A replay shows the records you import. A simulated day comes from the [generator](../generator/generate.py), which draws its own items, orders and stock from a config and a seed. The two read different inputs.

| Input | Replay | Simulated day |
| --- | --- | --- |
| Building | `meta.layout` and `master.locations` in the facility file | A site profile in `generator/profiles/`, named by `world.profile` or `--profile` |
| Items, orders, inbound and stock | `master` in the facility file and the event CSV | Generated from the `world` settings and the seed. Company records are not read. |
| Labor standards | Not read | A [labor standards file](labor-standards.md), named by `standards_file` or `--standards` |
| Output | The bundle and its ZIP export | `meta.json` with the master, event and handling files. See [what a generated day records](data-contract.md#what-a-generated-day-records). |

A day generated on your standards file still runs in a synthetic building on a synthetic order book. Twin does not score a run. A measure built on these records needs its own definition and evidence.

## Choose the extension point

| Need | Owner and boundary |
| --- | --- |
| Another WMS or WES format | Add a reader under `app/src/datasource/`. Map IDs, time zones and units once. Feed the shared [bundle validator](../app/src/datasource/bundle-files.ts). |
| A descriptive field | Use an existing record or event attributes. Test preservation through ZIP export and reimport. |
| A field that changes behavior | Define its meaning in [contracts](../app/src/contracts/) and its schema. Put replay logic in the owning flow or [equipment component](extending-twin.md). |
| A new downstream result | Build a headless reader on validated data. Reuse the relevant reducer, as [read-stock](../scripts/read-stock.mjs) uses [applyStock](../app/src/contracts/stock.ts). Give the result a schema, a version and a consumer test. |
| Your own labor times in a simulated day | Copy the [labor standards file](labor-standards.md) and name it with `--standards`. Keep a standard no model reads under `carried`. |
| A building of another size in a simulated day | Add a site profile under `generator/profiles/`. A profile sizes the building the generator lays out. The smallest is the standard building, 24 rack blocks and 30 faces per aisle. It does not read a floor plan or your location IDs. `use_profile` in [facility.py](../generator/facility.py) lists the keys and rejects any other. |
| A simulated day on your own items, orders and stock | New work in [demand.py](../generator/demand.py), where the generator draws them. Keep `meta.orderBook.digest` covering the day the run was given. |

## Verify a change

Run `npm run verify:contracts` after `npm run prepare:demo` with the Python 3.11 virtual environment active. It checks the readers and writers, validates the facility examples and runs the stock reader. The [transport cases](../verification/fixtures/master-records/transport-cases.json) exercise the same inputs against JSON Schema and the TypeScript validator. Cross-record rules, such as checking that an ASN names an inbound dock, also need tests against a complete facility.

For each change, show one valid input and the output a consumer reads. Include a rejected input and the reason. Keep optional additions compatible with earlier bundles. For a change in meaning, required fields or units, propose a new version, a migration example and tests for both versions. See the [agent skill](../.agents/skills/extend-data-contract/SKILL.md) and [PR requirements](../CONTRIBUTING.md#definition-of-done-for-every-pull-request).
