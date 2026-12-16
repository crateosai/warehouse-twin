# Create a replay with your coding agent

Drop a plan and warehouse files into **Create warehouse**. Download the handoff ZIP and open a Twin checkout in your own coding agent. Check that you can share the files with that agent. Twin processes the drop locally. Your agent may send files to its provider.

Ask the agent to follow `AGENT-HANDOFF.md`, inspect the files and ask one question at a time. Tell it which events you want to reproduce. When the export only records confirmed picks, a worker's route between bins remains unknown.

## Save and reopen a warehouse

Open the completed replay in **Import replay**. Leave **Save in My warehouses** checked to find it again under **Main menu → My warehouses**. Select a warehouse card to see its runs and their layout revisions. Uncheck the box to open a replay once.

Saved runs stay in this browser profile at this site address. Clearing site data removes them. Use **Export ZIP** for a backup or to move a replay to another browser. Drop the ZIP into **Import replay** to reopen it. The ZIP contains the facility, events and handling data. The display name stays in your browser. Check for confidential data before sharing.

## Try different runs

Choose **Import replay → Try sample files**. Review the three files and select **Open replay**. Press Play and check that B-07 has 16 BLUE units after the first pick. Saving is off by default for the sample.

To add movement, expand **Compare with modeled movement** before opening the sample. Choose **Configure a run**, or use **New scenario** on a saved recording. Each scenario opens separately from the original.

- **Event replay** shows the events in the files. Small picking warehouse has four synthetic picks and no worker or robot tracks.
- **Estimated routes** add estimated worker routes to a pick-only recording with no assigned operators. The pick times and bins stay the same.
- **Simulation** generates picks. Set the number of workers, robots and picks, then choose the interval between picks.

The header labels data origin separately from the mode. A synthetic example can run in Event replay. [How to read the results](evidence.md)

The route generator needs a rectangular floor with mapped rack bays and clear aisles. It routes around racks and fixtures. Workers and robots move independently and can cross paths. Use the agent handoff for more complex layouts.

## Build from a drawing and unit picks

Use `npm run build:handoff` for a scaled rectangular plan with one ground-level pick bin per rack. Each CSV row must describe one confirmed pick in whole units and give the opening stock for that bin and SKU. A repeated bin and SKU must have the same opening balance throughout the file. For other inputs, use the [warehouse skill](../.agents/skills/build-warehouse-twin/SKILL.md) to adapt the data first.

1. Inspect the ZIP manifest, plan revision, source headers and representative rows. Confirm the meaning of each transaction and the unit of measure. Check two independent spans of the drawing. Keep photos and unscaled sketches out of the measured layout.
2. Write a private mapping using [the synthetic example](../verification/fixtures/annex-mapping.json) as a field reference. Set the site, time zone, synthetic flag and original filenames. Record the owner's decision. Map the six column names to the source headers. Each timestamp must include a UTC offset or end in Z.
3. Record the plan outline and each rack as pixel rectangles in left, top, right, bottom order. Locate outbound exits by their center pixels. Give the ceiling and rack heights in metres. The view faces positive Z from the bottom edge. The lower right corner is the origin, X increases to the left and Z increases toward the top.
4. Calculate the reviewed ZIP's SHA-256 digest with `shasum -a 256 warehouse-agent-handoff.zip` and put the hexadecimal value in `archiveSha256`. A different ZIP requires another review.
5. From the checkout, run the two commands below. Keep all private paths outside the repository.

```sh
npm run build:handoff -- /private/input/warehouse-agent-handoff.zip /private/input/reviewed.json /private/output/replay
npm run verify:bundle -- /private/output/replay
```

Each rack rectangle reserves a storage footprint. Twin breaks broad footprints into rows of bays and draws cartons, bins and totes for scale. These details are illustrative. Check the inferred rows against the drawing before relying on them. The original footprint stays blocked for route planning.

Review `dimensionReview` in `coverage.json` beside the output. Compare the bin positions with the drawing and reconcile each closing count with opening stock minus picks. The playback window includes a second before and after the recorded picks. Its elapsed time does not establish a shift productivity rate.

Drop only `facility.json`, `events.epcis.json` and `handling.json` back into Twin. Select **Open replay**. Seek to the first and last pick, then back again. Confirm the bin marker, replay balance and clock against the export. Traffic and congestion need additional evidence.
