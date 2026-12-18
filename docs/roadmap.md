# Public roadmap

Warehouse Twin is a framework for building warehouse digital twins. You can [run a synthetic shift](../README.md#run-the-demos) or replay recorded events today. To call a deployment a digital twin, identify what it tracks at a real site and measure [how closely and how often it matches the site](evidence.md).

**Available** covers features you can try now. **Next** describes the improvements we plan to tackle first. **Exploring** lists ideas we’d like to test with contributors. We haven’t set delivery dates.

[Discuss a proposal](https://github.com/crateosai/warehouse-twin/discussions/categories/ideas) or read [how maintainers select work](../GOVERNANCE.md). Look for an issue labeled `accepted-scope` before starting a feature.

## Warehouse modeling and configuration

### Available

Use [Create warehouse](owner-replay.md) to prepare a floor plan and activity files for your coding agent. Review the scale, bin IDs and inferred shelving before importing the replay. You can save and reopen layout revisions in your browser.

### Next

Show a layout review before the first replay. Highlight dimensions inferred from a drawing and list any pick locations that couldn’t be placed.

### Exploring

Compare two floor plans and see which bins moved, which disappeared and which records need remapping.

## Automation and equipment library

### Available

[Configure conveyors and sorters](warehouse-components.md) or [add a reusable component](extending-twin.md). The study build includes cart, robot and shuttle examples. Some [library entries](../README.md#warehouse-entity-library) provide a 3D model only.

### Next

Show what each component accepts, what it can hand off and which behavior it simulates. Flag incompatible connections before a run, such as a carton conveyor feeding a station that accepts only pallets.

### Exploring

Let contributors share a working equipment configuration with a small test load, so others can try it in a different layout.

## Data interoperability and open standards

### Available

[Map a CSV export](data-contract.md#csv-import) to a matching facility, replay events using Twin’s EPCIS profile and [read a stock balance](data-exchange.md). A pick identifies a bin and time. It doesn’t establish the route between bins.

### Next

Add worked examples that trace a record from a warehouse management or execution system through import to the exported result. Show where units change and how to reconcile rejected rows with source totals.

### Exploring

Match records from two systems when they use different identifiers for the same carton. Keep ambiguous matches visible for review.

## Real-time synchronization

### Available

The [optional live demo](live-quickstart.md) streams synthetic pick confirmations through a reference gateway. A pick feed alone cannot establish current inventory or the positions of people and equipment.

### Next

Make the [pilot checks](live-monitoring.md) repeatable. Measure how long a pick takes to appear, interrupt the feed and verify which events arrive after reconnection.

### Exploring

Track equipment status alongside picks. Show when each source last updated so a fresh pick can’t make an old equipment reading look current.

## Simulation fidelity and scenario comparison

### Available

**What-if** compares configurations side by side against a baseline workload and labels the combined effect when several settings change. The rest of the activity follows the replay. Importing your records doesn’t yet let you simulate a full day in your own building. See [how to interpret comparisons](evidence.md#comparing-simulations).

### Next

Add a reproducibility check for shared comparisons. When someone reopens a study, flag any differences in the baseline, workload or model version before they rerun it.

### Exploring

Test how well a model reproduces shifts that weren’t used to tune it. Report where simulated queues and completion times diverge from observations before using the model for forecasts.

## Performance and visualization at scale

### Available

Use [pick density, traffic and congestion overlays](evidence.md#reading-the-numbers) to inspect activity in 3D. The [scale test](../verification/README.md#scale) exercises 200,000 observations across 1,024 equipment instances. Performance on your hardware will vary.

### Next

Publish repeatable measurements for loading a shift and jumping along the timeline. Include the browser, hardware and scene settings so contributors can compare results.

### Exploring

Load long shifts in smaller time windows and draw distant equipment in less detail. Check that selecting an object still shows the right event at the right time.

## Contribute an example

[Share a small synthetic example](../CONTRIBUTING.md) with the result you expected and what you saw. A few events and a sketch of one aisle may be enough. Keep customer names, site plans, real exports and screenshots of live operations out of public issues and pull requests.
