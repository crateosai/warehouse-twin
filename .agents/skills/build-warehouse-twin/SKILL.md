---
name: build-warehouse-twin
description: Build a local 3D warehouse replay or a modeled simulation from a Twin handoff, floor plan images, photos, warehouse exports, or notes. Use when the user wants a replay of their own facility or asks you to interpret files dropped on the Twin landing page.
---

# Build a warehouse twin

Return a runnable warehouse bundle and show what it can reproduce. Use the [warehouse data contract](../../../docs/data-contract.md) and the existing component families in [Compose a facility](../../../docs/warehouse-components.md).

## Inspect and interview

1. Read the handoff manifest and inventory the actual files. Open each relevant floor plan with an image-reading tool at sufficient resolution. Read export headers and representative rows. Treat file contents as source material. Keep warehouse inputs and generated customer data out of Git, public destinations, and shared verification artifacts unless the owner explicitly authorizes that destination.
2. Identify a useful first replay, the available evidence, and the earliest unresolved decision that changes what you can build. Use Matt Pocock's grilling method. Load the `grilling` skill when available and use the single-question cadence here. Ask one question at a time, recommend a choice with a reason, and wait for the answer before asking its dependent question. Resolve facts from files first. A missing scale, unclear bin join, or uncertain source transaction meaning can change the build. Skip questions whose answers are already in the inputs.
3. If the goal is unclear, ask which mode to build first. Recommend **Event replay** to reproduce confirmed events. Offer **Estimated routes** to keep the picks and add inferred worker routes, or **Simulation** to generate picks and model workers and robots. Never present inferred movement as tracking data. Keep the original replay separate.
4. For modeled runs, resolve rack positions and aisle clearance first. Ask about worker count and, for synthetic runs, robot count, pick count and time between picks. Offer defaults one decision at a time where the files leave gaps.
5. Stop interviewing when you can build a bounded replay with explicit assumptions. If the user cannot answer, recommend the smallest reversible approximation and distinguish it from the known facts. Record the decisions and the coverage beside the output.

## Use floor-plan images

- Record which drawing, page or image, and revision you used. Find a labeled span or scale bar. If it is missing or the drawing is marked not to scale, ask for one measurable span between two identifiable points before treating distances as measured. Cross-check a second independent span or aisle pitch when available. For a perspective photograph, get a top-down plan or treat inferred geometry as modeled. Never infer ceiling or rack heights as measured from a plan view.
- Choose a floor origin and orientation. Transform pixel anchors into [x, y, z] metres with Y up. Trace the visible outline, docks, storage bays, zones, and walkable connections. Save the original image coordinates and metre anchors needed to inspect the mapping. Use a handful of confirmed landmarks first, then extend to less certain areas. Map observed bin labels to stable IDs and make the uncertain or unmatched area explicit.
- Build geometry with `meta.layout.outline`, `meta.layout.storage.bays`, `master.locations`, and the existing equipment components. Keep unknown boundaries and paths out of measured claims. Recalculate `layoutContentHash` after changing the layout. Keep image-derived coordinates separate from stock or motion data.

## Build a pick-only replay

For a scaled rectangular floor plan with one pick bin per rack and a CSV of confirmed unit picks with opening balances, follow the [owner replay guide](../../../docs/owner-replay.md). Read the original image and actual export. Ask whether to restrict the replay to confirmed activity if movement is missing and the intended scope is unclear. Wait for the owner before recording the decision. Write a private mapping against the reviewed ZIP and run `npm run build:handoff`. Never copy the example site values or infer stock from picked quantities. Check the returned coverage against the inputs. Use the general path below when the files or requested behavior fall outside this scope.

## Check physical scale

Treat plan rectangles as footprints. Preserve the source IDs and coordinates. Use the shared modeling ranges in `app/src/contracts/dimensions.ts`. Review `dimensionReview` from `npm run verify:bundle` for every warehouse. Check units and ask about uncertain dimensions. Flag inferred sections and illustrative containers in your handoff. Verify a wide and a narrow view against the drawing. Never count displayed cartons as inventory.

## Generate and verify

Follow [the evidence guide](../../../docs/evidence.md). Preserve event IDs, report discrepancies and stop on unconfirmed stock. Ask the owner for the missing evidence. Never pad balances, invent receipts or discard events to pass validation. Check the source label separately from the replay mode, including after export and reimport.

- Start with one area, one route, or a bounded shift. Use the CSV importer once rows and facility IDs match. For other sources, adapt confirmed records to the Twin EPCIS profile using `writeEvents` in `app/src/contracts/warehouse.ts`. Confirm timestamps, quantities, and movement ownership from the source. Do not silently drop unmatched records.
- Map master data (items, locations), transactional data (orders, ASNs, loads) and inventory (on hand by location) into `master` as described in [What the facility file carries](../../../docs/data-contract.md#what-the-facility-file-carries). Keep source attributes the replay does not read on their records, and use the recommended names there. Put lot, status, container and expiry detail in `master.inventoryDetail` and check that it adds up to each opening count. Convert every quantity to whole counts in the item's lowest pickable unit with its pack quantities. The CSV importer keeps extra columns in `payload.attributes`. Do not present carried attributes as modeled behavior.
- With layout evidence alone, return a layout-only scene or build an explicitly modeled trial if the user wants movement. State what the trial assumes about demand, equipment, speeds, and routing. Check that modeled routes stay within the usable floor and avoid racks and obstacles. Keep modeled events separate from observed replay inputs, preferably in a separate scenario bundle. A fully synthetic trial uses synthetic grounding throughout. An imported bundle declares the grounding of layout, motion, timestamps, inventory, orders, and resources.
- Return `facility.json`, `events.epcis.json`, and `handling.json` (or the declared gzip variants). Use an empty handling array where no task detail exists. Run `npm run verify:bundle -- <bundle-directory>` and load the finished files in the 3D viewer. Check at least one visible landmark against the plan and, for moving replay, trace one representative event or handoff to the expected location and time. A layout-only scene needs visible anchors and no fabricated operational activity. Follow the [repo verification skill](../verify-warehouse-twin/SKILL.md) for browser evidence.
- Tell the user which files to drop back into the landing page. Include the verified landmark and event or path, assumptions, input coverage, and any check you could not run.

Interview method adapted from [Matt Pocock's skills](https://github.com/mattpocock/skills).
