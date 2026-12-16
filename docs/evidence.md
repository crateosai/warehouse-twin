# What can I learn from a replay?

Start with the labels above the scene. **Synthetic data · Event replay** means the viewer follows a file of example events. A worker who appears when you select **Estimated routes** is part of a model. The original file still contains the same picks.

Twin is the project name. Calling a deployment a digital twin requires evidence about the physical system it represents. Identify the site and state variables, specify the synchronization interval and fidelity, measure both and explain how discrepancies are resolved. A file import alone demonstrates replay. See the [Digital Twin Consortium definition](https://www.digitaltwinconsortium.org/initiatives/the-definition-of-a-digital-twin/).

## What can I open?

| Input | What Twin can do |
| --- | --- |
| Replay ZIP or facility, events and handling files | Open a bundle that matches the [warehouse profile](data-contract.md). |
| Mapped CSV and matching facility JSON | Check IDs, timestamps, references and replay balances. Confirm packaging and units before mapping. Extra columns stay with their events and are not interpreted. |
| Other WMS, WES, WCS or EPCIS exports | Have your agent map the records first. Document omitted records, reversals, late arrivals and duplicate handling. |
| Plan, image, spreadsheet or notes | Include them in a [handoff](owner-replay.md). Review the scale, bin mapping and inferred shelving. The cartons illustrate scale. |
| Optional live gateway | Follow positive pick observations. Check freshness and gaps before interpreting a quiet period. |

Choose **None** and **Why this view?** for the declared origin of layout, movement, timestamps, inventory, orders and resources when available. The source supplies these declarations. A drawing can establish a footprint while leaving individual shelves unknown.

## Stock

A bin starts with 18 BLUE units. A pick of 1,000 would leave a shortfall of 982. Twin reports **Stock unconfirmed** and stops before saving. Keep the event and check whether the extract missed a receipt. A receipt for 982 before the pick covers it. The same receipt after the pick leaves the earlier discrepancy unresolved.

Replay balances include supplied receipts, putaway, replenishment, decanting and picks. Transfers need both a source and a destination. A station pick can debit a different storage bin. Missing movements can leave a plausible but incomplete balance. Compare against independent counts before treating it as physical stock.

Lot, status and container rows in [inventory detail](data-contract.md#inventory-detail) must add up to the bin's opening count. Replay balances use the counts. They do not follow lots or containers, so a balance cannot show which lot remains.

## Reading the numbers

- **Units handled** sums quantities at putaway, replenishment, decant, pick and pack completion. Picking and packing three units can count six touches. Split picks count each quantity once. **Elapsed** runs from the start of the replay to the playhead, including idle time. Neither measures labor hours.
- **Pick density** counts confirmations at a location. **Traffic** uses path distance. **Congestion** sums supplied queue times. Traffic and congestion use a rolling replay hour. Explicitly modeled overlap estimates demand beyond one worker in the same aisle in ten seconds.
- **Alerts** use available records across the full replay. Expand the summary for skipped checks. An alert can show up to 12 source IDs. The tour samples up to eight alerts, rotating through check types. Times can overlap. Adding them together would double count time.

| Check | When an alert appears |
| --- | --- |
| Pick queues | Queue durations at one location sum to more than six minutes. |
| Aisle concentration | A mapped aisle exceeds twice the average among aisles with picks. Counts of 90, 5 and 5 give 2.7 times the mean in the first aisle, even with zero wait. |
| Packing | The oldest matched carton at palletization exceeds the build timeout plus wrap time. Defaults are 12 minutes and one minute. On a store-route day a pallet stays open for its truck's freight and the build timeout does not close it before the truck's cut, so this check reads long there. |
| Staging | Time from palletization to a matching load scan exceeds the dispatch limit, 60 minutes by default. The display sums qualifying pallet durations. |
| Gate to dock | More than 60 minutes pass between arrival and docking for the same trailer. This includes maneuvering. |
| Assignment delay | Group picks by operator and assignment time. Sum the portion of each first-start delay beyond 20 minutes. Flag a zone at one hour of excess. This does not establish a staffing shortage. |

## Comparing simulations

Estimated routes assign visits in rotation and assume walking at 1.2 m/s. Generated robot trips use 1.6 m/s and run independently. Paths can cross. A robot visit does not establish who picked an item.

**Compose** exports a draft. **What-if** compares selected components against a baseline workload. Inspect the assumptions for the selected model. Other activity follows the replay. Hold inputs fixed to isolate a change and describe multiple changes as a combined effect. A simulated difference alone cannot predict a site's throughput or justify a staffing decision.
