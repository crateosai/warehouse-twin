# Warehouse data contract v1

A replay bundle contains `facility.json`, `events.epcis.json`, and `handling.json`. When the facility metadata declares gzip, the event and handling filenames end in `.gz`. The facility file stays plain JSON.

- `facility.json` declares the Twin schema version, site, metre units, playback window, and physical layout. It can declare an IANA `timeZone` for CSV import and an `eventSource` URI for the originating system. The location map links bin IDs to positions in right-handed coordinates with Y up. Master data also carries the items, inventory, orders, resources, loads, and trailers needed by the replay. It can also carry ASNs, a truck schedule, inventory detail and attributes the replay does not read. See [What the facility file carries](#what-the-facility-file-carries).
- `events.epcis.json` uses the GS1 EPCIS 2.0.1 context and a Warehouse Twin profile version. A positive pick observation uses an `ObjectEvent` with `OBSERVE`, the picking business step, the actual pick location, and a whole item count. Confirm the SKU and its packaging level with the source system before mapping the count. See [Quantities](#quantities). Motion, operational state changes, and zero-quantity picks use the `twin:ReplayEvent` extension. Events are ordered by timestamp and then source record ID.
- `handling.json` is an optional source of task detail represented by an empty array when absent. When supplied, it contains task IDs, time windows, and references to the events that support each task.

The `master.inventory` map records opening stock. Each key joins a location ID and a SKU with `|`, and each value is a nonnegative count. Replay checks each debit in source order against the opening balance and earlier movements. A missing balance without a prior credit or a shortfall stops the import before saving. Keep the original files. Check the event ID, timestamps, SKU packaging and any missing movements with the warehouse owner. A passing balance describes only the supplied ledger. Put lot, status, container and expiry detail beside the counts in [`master.inventoryDetail`](#inventory-detail). [Coverage and worked discrepancy](evidence.md#stock)

New Twin event IDs combine the source, system, timestamp, and local record ID. A CSV event keeps its ID when another export from the same source includes it. Before sharing an export across systems, use a stable `eventSource` URI you control, especially if your site ID is reused elsewhere. The reader also accepts prior v1 bundles that used only the local record ID.

Twin accepts a warehouse-specific EPCIS 2.0 profile with its own context, site, version and record extensions. Positive picks require a single quantity, with no unit field. The GS1 schema checks document structure. This check does not certify general interoperability or implement capture and query services. Twin checks its warehouse profile, site, bin references, event order, and replay invariants. The simulated AMR workday includes the tail of the shift when movements continue beyond the planned window. [Facility JSON Schema](../schemas/facility.schema.json) · [GS1 EPCIS 2.0.1 artifacts](https://ref.gs1.org/standards/epcis/2.0.1/artefacts)

Run `npm run verify:bundle -- <bundle-directory>` before opening a generated bundle in the viewer. The command checks the bundle and reports the site, record counts, and declared provenance.

## What the facility file carries

Twin preserves extra attributes when you save, export and reopen a replay. The models use only fields with defined behavior. See [what changes in each scenario and how to read a balance](data-exchange.md).

| Data | Block | Contents |
|---|---|---|
| Master data | `master.skus` | Item master keyed by SKU |
| | `master.locations` | Bins, doors, stations and staging locations keyed by location ID |
| | `master.carriers` | Optional carrier names keyed by carrier ID |
| | `master.resources` | Workers and equipment keyed by resource ID |
| Transactional data | `master.orders` | Outbound orders and their lines |
| | `master.asns` | Optional advance ship notices for inbound trailers |
| | `master.loads`, `master.trailers` | Outbound loads, and the inbound and outbound trailers |
| | `master.trucks` | Optional store-route departure schedule |
| Inventory | `master.inventory` | On-hand count by location and SKU when the replay starts |
| | `master.inventoryDetail` | Optional lot, status, container and expiry rows behind those counts |

Other blocks under `master` are kept as supplied. Activity such as receipts, putaway, picks and shipping belongs in the event file. [The synthetic records example](../verification/fixtures/master-records/facility.json) carries each block below.

### Items

The replay checks item references by `id`. When you select an actor, it shows the item's `name`, `velocity`, `unitsPerCase`, `casesPerPallet`, `stackHeight` and `pickUnit`. The generator writes and uses these fields for the items it simulates, together with `dims` (length, width and height of one unit in metres), `weight` (kilograms per unit) and `family`. Twin carries every other item field and does not interpret it.

Use these names for common item attributes so that agents and later models read them the same way. Quantities count units, the item's lowest pickable unit.

| Field | Meaning |
|---|---|
| `ti` | Cases per pallet layer |
| `hi` | Layers per pallet |
| `innerPackQty` | Units in an inner pack |
| `layerQty` | Units in a full pallet layer |
| `stackable` | `true` when other freight can rest on this item's case or pallet |
| `maxStack` | Most cases of this item stacked one on another. Pallets high stays in `stackHeight`. |
| `packLevels` | Array of pack levels. Each has `level` (`EACH`, `INNER`, `CASE`, `LAYER` or `PALLET`), `qty` (units in the level), `dims` in metres and `weight` in kilograms. |
| `gtin` | Item barcode, as text |
| `tempClass` | Storage temperature class, for example `AMBIENT`, `CHILLED` or `FROZEN` |
| `hazmat` | `true` when the item is regulated as dangerous goods |
| `conveyable` | `true` when cases can travel on conveyor |
| `lotControlled` | `true` when the source tracks the item by lot. Lot numbers go in inventory detail, order lines and ASN lines. |

### Orders and locations

The replay reads an order's `id`, its `service` level and its `lines`. Event references resolve a line by its `id`. The inspector shows a line's `sku`, `qty` and `pickType`. The generator also writes `shipBy` and, on a day with store routes, `store`, `route` and `truckId`. For other order attributes use `customer`, `store`, `orderType`, `priority`, and `lot` on a line that names a lot. Twin carries them and does not interpret them.

The replay reads a location's `id`, `type`, `zone` and `pos`, and `level`, `stackMax` and `aisle` when present. For other location attributes use `maxWeight` (kilograms), `slotDims` (width, depth and height in metres), `pickZone`, `locationClass` and `pickSequence` (a number that orders the pick walk). Twin carries them and does not interpret them.

### Inventory detail

`master.inventory` stays the count of record, and replay balances start from it. Teams that track lots or batches put the detail in `master.inventoryDetail`. Each row has `location`, `sku` and a whole `qty`. A row can add `lot` (lot or batch number), `status` (inventory status as the source names it), `lpn` (pallet or container ID), `expiry` (a date as text, preferably ISO 8601) and any other attribute.

```json
"inventory": { "B-07|BLUE": 18 },
"inventoryDetail": [
  { "location": "B-07", "sku": "BLUE", "qty": 12, "lot": "L2611-A", "status": "AVAILABLE", "lpn": "PLT-0041", "expiry": "2027-05-31" },
  { "location": "B-07", "sku": "BLUE", "qty": 6, "lot": "L2611-B", "status": "HOLD", "lpn": "PLT-0042" }
]
```

Each row must name a known location and SKU. `lot`, `status`, `lpn` and `expiry` are text. Where rows exist for a location and SKU, they must add up to that key's opening count. A bin and SKU with a count and no rows is valid. A difference stops the import before saving and names the bin, SKU, opening count and detail total, as other stock discrepancies do. Correct whichever side the source contradicts. Do not change a count to match a partial detail extract.

Twin carries the detail and does not interpret it. It does not assign picks to lots, follow lots or containers through events, apply status holds or read expiry dates. A replay balance by bin and SKU says nothing about which lot remains.

### ASNs

`master.asns` maps each ASN ID to the notice an inbound trailer was planned from. A notice can give its `trailerId`, its `appointment` in epoch milliseconds, its planned `doorId` and its `lines`. Each line has a `sku` and can add `pallets`, `unitsPerPallet`, `qty` (expected units) and `kind`. `PALLET` means whole pallets. `CASE` means one lot of `unitsPerPallet` units in whole cases that arrives on a mixed pallet, with `pallets` set to 1. Notices and lines keep other attributes, such as a line's `lot`.

The trailer must exist in `master.trailers` and be inbound (`"direction": "IN"`). A trailer can carry more than one notice: each notice names the trailer. A notice can leave out `trailerId` until a trailer is assigned. The door must be an inbound dock (`DOCK_IN`), and each line's SKU a known item. Counts are whole and non-negative. A line with a partial pallet gives a `qty` below `pallets` times `unitsPerPallet`, and Twin does not compare the three. Receipts still come from `RECEIPT_SCAN` events. Twin does not compare receipts with notices. The generator writes `master.asns` for each day it generates.

### Trucks and carriers

`master.carriers` maps each carrier ID to its `name` and `code`, the short code drawn on the trailer side. The inspector shows the carrier name when a load or trailer references it. A day with store routes carries `master.trucks`, keyed by truck ID. Each truck gives its `route`, `carrier`, scheduled departure `departs`, `spotAt` (when its trailer is due at the door), `stagedBy` (when its freight is due in staging) and `orderIds`. `trailerId` and `loadId` name the trailer and load that carried it, or are `null` until known. Times are epoch milliseconds. The replay does not read `master.trucks`. Departure events carry the truck ID.

## Quantities

Event quantities are whole counts in the item's lowest pickable unit, the unit that `unitsPerCase` and `casesPerPallet` multiply. Convert case or pallet quantities with the item's pack quantities before import. Two cases of an item with `unitsPerCase` 6 is a quantity of 12. Opening counts, inventory detail, order lines and ASN lines count the same unit. Twin rejects a pick with a unit of measure in a CSV column, event details or event attributes. The check ignores capitalization of `uom`.

## Shuttle storage replay

The shuttle study exports the takeaway belt and sort lanes in `meta.layout.outbound`. Belt geometry uses `[x, z, surface height]` in metres. A carton’s `CONVEY` path uses replay coordinates `[x, height, z]` and starts on the belt.

The simulated worker lifts, turns and places the carton during the final six seconds of `CARTON_CLOSE` (or the whole task if shorter). Twin requires a linked `CARTONIZE` event marked `payload.modeledHandoff: "counter-to-belt"` and a matching conveyor trip at closing time. These gestures illustrate the simulation. A pick record alone supplies no evidence of how a worker moved.

Register each shuttle bank as a `shuttle-storage` component in `meta.layout.components`. Give it a storage location, a `positionCount`, pick station location IDs, and decant stations with a named pallet location. Put the opening tote IDs and zero-based positions in `master.shuttleStorage[componentId].totes`. Opening stock is part of the day's master data and can change while the layout hash stays the same.

These observations use `twin:ReplayEvent` with `refs.componentId` pointing to the shuttle bank:

| Event | Recorded behavior |
| --- | --- |
| `ASRS_MOVE` | The actor is a tote. The event carries its named handoffs, duration, finite path and timeline. `payload.trip` describes the move. For `retrieve` and `supply`, `pos` is the slot being vacated. For `return` and `store`, `pos` is the slot being filled. `relocate` takes `pos` and `to`. `transfer` connects two pick stations and `empty` goes from pick to decant. A tote frees its old slot at departure and fills its new slot at arrival. |
| `GTP_OPEN` | An operator opens a carton at a named pick station. Supply the carton ID and its position. |
| `ASRS_DECANT` | An operator adds a positive whole quantity of a SKU to the tote at a decant station. Use the pallet location and the storage location as the inventory endpoints. Carry the tote ID in `refs.lpn` and the decant station in `payload.station`. |
| `ASRS_STAFF` | A worker arrives at or leaves a configured pick or decant station. Use the worker ID in `actorId`, the station in `toLoc`, and `payload.present` to record arrival (`true`) or departure (`false`). A worker and a station each have at most one active assignment across the facility's shuttle banks. |

Bundles without a shuttle component continue to use the same warehouse v1 profile. A configured shuttle needs its opening tote record even when the tote list is empty.

A `PICK_CONFIRM` can use `payload.inventoryFrom` when the item is picked at a workstation and the source debits stock from a different named location. The EPCIS read point remains the physical pick location. Set `payload.part` to `true` for every confirmation except the one that closes a split order line. Each confirmation still moves its stated quantity and contributes handling measurements. The line counter advances when the last confirmation completes the line.

Cart picking uses `CART_SETUP` and `CART_DROPOFF` replay events. Use `actorId` for the worker moving the cart and a known location as the station. `CART_SETUP` carries a distinct carton ID in `refs.lpn` and can specify its zero-based `payload.slot`. `CART_DROPOFF` records the worker stopping to unload. Subsequent handling events transfer the cartons to their next location.

## CSV import

Provide a matching facility document and a CSV with `event_id`, `event_time`, `event_type`, and `system` columns. Use an ISO 8601 timestamp with a zone offset. Declare the warehouse's IANA `timeZone` in the facility document, or supply its actual `event_time_zone_offset` for each row. The warehouse offset describes local time at the event, so a CSV timestamp expressed in UTC can still produce a nonzero EPCIS offset. An optional `site` must match the facility. A positive `PICK_CONFIRM` uses `from_location`, `sku`, and an integer `quantity`. Other optional columns include `to_location`, `actor`, `duration_ms`, and the JSON objects `references` and `details`.

The importer keeps any other column with its event. It writes the cell as text in `twin:record.payload.attributes`, keyed by the column header, and omits empty cells. The replay does not read these attributes. A `details` object can also carry `attributes`. A column and a `details.attributes` entry with the same name must agree. A `PICK_CONFIRM` row with a `uom` value is rejected. Convert the quantity to the item's lowest pickable unit first, as described in [Quantities](#quantities), and remove the `uom` value. On other rows a `uom` column is kept as an attribute like any other column, and Twin still reads `quantity` in the lowest pickable unit.

```sh
npm run import:csv -- events.csv app/public/dataset/facility.json app/public/dataset/imported
```

The command lists the columns it kept as attributes. [The records example](../verification/fixtures/master-records/events.csv) has `lot`, `pick_list` and `reason_code` columns. Import it with [its facility file](../verification/fixtures/master-records/facility.json), which carries the item, order, location, ASN, truck and inventory detail records described above.

Open `/?dataset=imported` on the local development server. Use `verification/fixtures/pick.csv` to try the importer with the synthetic warehouse. The viewer labels the event stream as a CSV import and retains the facility's layout provenance. The normal static build ships the synthetic demos and small picking example. Keep authorized warehouse exports and their generated bundles in private storage.

## Worked pick example

[The synthetic CSV row](../verification/fixtures/pick.csv) records five units of `SKU-0193` picked at bin `A11E01-L0`. Import it against the prepared seed-42 facility. After advancing replay one tick, the viewer shows `Last pick: A11E01-L0`. [Browser verification](../verification/README.md)

| Input | Output | Meaning |
|---|---|---|
| `event_type=PICK_CONFIRM`, `quantity=5` | EPCIS `ObjectEvent`, `action=OBSERVE`, CBV `picking` | The row records a completed physical selection for an order. Check this meaning with the source owner before mapping a warehouse transaction code. |
| `event_time=2026-06-15T09:34:43.466Z` and facility `timeZone=UTC` | `eventTime=2026-06-15T09:34:43.466Z`, `eventTimeZoneOffset=+00:00` | The observation time and the site's offset at that time. |
| `from_location=A11E01-L0` | `readPoint.id=urn:crateos:twin:location:A11E01-L0` | The place where the pick was observed. The facility location map supplies the bin's coordinates. |
| `sku=SKU-0193`, `quantity=5` | `quantityList` with `epcClass=urn:crateos:twin:item:SKU-0193` and `quantity=5` | The class identifier and whole-unit count. Confirm the source SKU's packaging level before counting units. |
| `event_id=E0007886`, `system=WMS`, `actor=PK-08` | Source-scoped `eventID` with system and actor in `twin:record` | The event can be traced back to the source row. The Twin record carries replay details. |

## Use existing EPCIS identifiers

By default, Twin writes local bin and SKU IDs as Twin URNs. If your facility or catalog already assigns globally scoped URIs, add `epcisIdentifiers` to `facility.json` and map each local key to its assigned URI. Keep the local keys in the CSV and master data.

```json
{
  "epcisIdentifiers": {
    "readPoints": { "A11E01-L0": "https://example.org/sites/dc-1/bins/a11e01-l0" },
    "epcClasses": { "SKU-0193": "https://example.org/catalog/sku-0193" }
  }
}
```

Twin writes those URIs to `readPoint.id` and `quantityList[].epcClass` and resolves them back to the facility's bin and SKU during replay. Provide an absolute URI for each mapped key and use each URI once per map. IDs without a mapping keep their local Twin URNs. The `eventSource` URI scopes event IDs independently.

Twin emits `twin:ReplayEvent` for AMR movement and zero-quantity picks. A consumer can interpret the standard fields in positive pick observations. Twin replay also needs the profile extensions and facility document. CI checks the GS1 EPCIS 2.0.1 JSON Schema and the Twin facility schema. [GS1 ObjectEvent](https://ref.gs1.org/epcis/ObjectEvent) · [GS1 CBV picking](https://ref.gs1.org/cbv/BizStep-picking)

## Correcting input errors

| Error | Correction |
|---|---|
| An event references an unknown location | Check the event ID in the error. Map its read point or movement endpoint to a location in the accompanying facility document. |
| An event references an unknown SKU | Match the CSV SKU to an entry in `master.skus` in the facility document. |
| A CSV pick has a unit of measure | Convert the quantity to the item's lowest pickable unit with its pack quantities, then remove the `uom` value. |
| Inventory detail differs from the opening count | Compare the rows for the reported bin and SKU with `master.inventory`. Correct whichever side the source contradicts. |
| An ASN names an unknown or outbound trailer | Point `trailerId` at the inbound trailer in `master.trailers`, or leave it out until a trailer is assigned. |
| An ASN line references an unknown SKU | Add the item to `master.skus` or correct the line's SKU. |
| A CSV row is missing a required value | Check `event_id`, `event_time`, `event_type`, and `system` on the reported row. |
| An event time is missing or invalid | Check the calendar date and offset in the source event, then confirm it falls in the facility replay window. |
| The bundle uses an unsupported Warehouse Twin profile | Regenerate the events with the importer for this Twin version, or use a Twin version that supports the bundle's profile. |

In the replay, open **Why this view?** to inspect the layout source and the provenance of motion and timestamps. A CSV pick reports the selection event. The viewer labels modeled motion separately in its evidence panel.

## What a generated day records

Twin does not score a day. It ships no scorecards, targets, or cost and value calculations. The viewer's counters and alerts describe the replay on screen, as [Reading the numbers](evidence.md#reading-the-numbers) explains. The files hold the records a measurement would read, and this section names them. A replay opens the same way with or without the optional blocks. An imported replay carries only what its source supplied.

### Handling records

`handling.json` has one row for each task a person or a machine performed. Times are epoch milliseconds and durations are milliseconds.

| Field | Meaning |
|---|---|
| `id`, `type`, `status` | The task ID, the task type as the producer names it, and `DONE`, `SHORT` or `EXCEPTION` |
| `operatorId`, `equipmentId` | Who performed the task and with what. `operatorId` is the key `meta.shifts.people` uses |
| `sku`, `qty`, `lpn`, `orderLineId`, `waveId` | What was handled, in the item's lowest pickable unit, and what it belonged to |
| `fromLoc`, `toLoc`, `zone` | Where the task ran |
| `assignedTs`, `startTs`, `endTs` | When the task was assigned, started and finished |
| `travelMs`, `handleMs` | Time spent moving for the task and time spent handling at the workplace |
| `eventIds` | The events the row summarizes, so a row can be checked against the log |
| `pickType`, `exception` | Present on picks, and on tasks that ended short, damaged or not found |

### Event details on a store-route day

The generator adds these payload fields when a day runs store routes. A replay without them is valid.

| Event | Payload | Meaning |
|---|---|---|
| `WAVE_RELEASE` | `truckId`, `scheduledDepart`, `latestRelease`, `pulledForward` | The truck a release serves, its scheduled departure, the latest time the plan could release it, and whether it was released ahead of its turn |
| `TRUCK_DEPART` | `truckId`, `scheduledDepart`, `complete` | The scheduled departure of an outbound store truck, and whether every order of the truck was aboard |
| `SHIP_CONFIRM` | `qty`, `kind`, `parentLpn` | Units confirmed for a `CARTON` or a `PALLET`. A carton that names a `parentLpn` is also inside that pallet's confirmation |

### Outbound pallets

The generator fills an outbound pallet from the freight. No setting gives a pallet a fixed number of cartons.

- A pallet of shipping cartons closes when the next carton does not fit by cube or by weight. A carton takes the cube of its box (`cartonDims`), or of its contents when they are more than the box holds. It weighs the items in it. Both come from each item's `dims` and `weight`.
- A pallet also closes when every place in its stack is taken. The stack is whole cartons across the footprint, in whole layers up to the build height. On the default pallet that is 54 places, one more than the 53 cartons its cube takes, so cube closes it first. From a `fill` of 0.86 the 54 places close it, so a higher `fill` adds nothing more.
- On a store-route day a pallet stays open for its truck's freight. It closes when it is full, when its truck's last carton is on it, or when another truck needs its spot. A carton that came up empty is set aside and is not waited for. Before the truck's cut no timer closes it. If freight is still to come at the cut, the pallet closes then. The cut is the truck's staged-by time less one pallet labeled, wrapped and staged at the standard. A pallet started after the cut closes when `policy.times.build_timeout_ms` has run from its first carton, so late freight leaves on short pallets.
- On a day without scheduled trucks a pallet builds by carrier at a pack stand or a sort lane's end. It also closes when `policy.times.build_timeout_ms` has run from its first carton.
- Cases picked to a pallet take the share of a pallet that the item's `casesPerPallet` gives. An order's case lines go on pallets in line order, each line whole. A line that does not fit the pallet being built starts the next.
- A full-pallet line moves one pallet at a time. One pallet is `casesPerPallet` cases of `unitsPerCase` units. Each pull is its own `PICK_CONFIRM`, and every one but the last to confirm sets `payload.part`, so the line counts once.

`policy.pallet` holds the limits: `length_m`, `width_m`, `build_height_m`, `fill` and `max_kg`. The defaults are assumed: a 48 by 40 inch pallet built 60 inches high above the deck, 85 percent full by cube, 680 kg. Set them to the site's own.

The release plan counts each truck's pallets by the same rule. It makes the truck's cartons as the building will make them at release: in the order of the pick path where a cart or a robot fills the cartons, and in line order where a shuttle module does. A building with none of the three counts in line order. It puts those cartons on pallets one after the other. `meta.standards` records the count for each truck as `pallets`. The floor can build more than the plan counted. Cartons can reach the lane in another order, and a pallet closes early when another truck needs its spot or the truck's cut comes.

The limits must take at least one shipping carton: a footprint the carton fits on, a build height of one carton or more, and the cube of one carton after `fill`. A config that does not is refused.

| Event | Payload | Meaning |
|---|---|---|
| `PALLETIZE` with `kind` `CARTON` | `slot`, `size`, `kg`, `litres` | The carton's place in the stack, counted from 0. Its size as it lies on the pallet, in metres: along the pallet, up, and across. The weight of its contents in kilograms and the cube the pallet counts it at |
| `PALLETIZE` with `kind` `PALLET` and `consumed` | `cartons`, `layers`, `stackHeight`, `stackFootprint`, `kg`, `litres` | The cartons on the pallet, the layers it stands, the height of the stack above the deck in metres, what a full layer covers along and across the pallet in metres, and the weight and cube of its cartons |

What the rule leaves out:

- A trailer has no cube or weight check. `policy.dispatch.units_per_trailer` is a count of pallet positions, read on a day without scheduled trucks. A scheduled truck takes every pallet staged for it.
- The default day and the robot parcel demo do not cartonize. An order's each lines ride as one carton, counted at the cube and weight of its contents. The stack is still recorded and drawn as one shipping carton a place. On those days `slot`, `size`, `layers` and `stackHeight` describe that drawn stack, and `litres` is more than the drawn stack holds.
- A carton weighs its contents. The box and the pallet add nothing.
- The viewer draws the pallet under a stack 1.2 by 1.0 m whatever `policy.pallet` says. The cartons and the wrapped load follow the configured footprint, so a stack on a wider pallet overhangs the drawn one.
- A case line of more cases than one pallet holds is not split.
- An inbound mixed pallet holds up to `world.demand.case_pallet_cases` cases. That is a count, with no cube or weight limit.

### Run records in `meta`

All of these are optional. The generated store-route study days write every one. The default demo day writes `meta.config` and `meta.scenario` only.

| Block | Holds |
|---|---|
| `meta.orderBook` | `digest`, a fingerprint of the day the run was given: the items, the orders with their carriers, the stock on hand and, on a store-route day, each order's store and every truck. Two runs with the same digest faced the same day. `kind`, `orders`, `lines`, `units`, `routes`, `trucks` and `stores` describe it |
| `meta.shifts` | `people`, keyed by operator ID. Each person has a `role`, a `shift`, and a `start` and `end`. `gaps` lists breaks and lunches. A gap states `paid`, its `scheduled` time and `minutes`, and its `start` and `end` once taken. `shifts` gives each shift's hours and `crew` the people planned for each shift |
| `meta.standards` | Written when `policy.standards.on`. Each task's elements, travel, allowance, normal time and standard time in seconds for this building, the distances used in metres, and the planning windows by receipt and by truck |
| `meta.standardsFile` | The labor standards file the day named. `name` is the file's own name. `digest` is the first 16 hexadecimal characters of the SHA-256 of the file's values. `derived` lists the `policy.times` fields the generator computed from the file's element times for that building. It never carries a file path. See [Labor standards](labor-standards.md) |
| `meta.stockCheck` | Units by the producer's stock class: `open`, `received`, `picked` and `close`, with `at` giving the closing units by kind of location |
| `meta.config`, `meta.scenario` | The configuration and the scenario the run used, including every value under `policy.standards` and `policy.times` |

Roles, shift names, task types and stock classes are free text. A producer names its own. A scenario made in the viewer copies `meta` from its source, so a block it keeps describes the source day.

Anyone who builds a measure on these records follows [the contributor guide](../CONTRIBUTING.md): name the input, units, denominator, time window, coverage and assumptions. [The evidence guide](evidence.md) says what a simulated difference can and cannot support.
