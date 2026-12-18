---
name: verify-warehouse-twin
description: Verify warehouse replay, data contracts, or AMR behavior in the Warehouse Twin repository. Use when a change needs runnable evidence against the synthetic demos or the recorded warehouse replay baseline.
---

# Verify Warehouse Twin

For edits confined to `README.md`, `CONTRIBUTING.md` or Markdown under `docs/`, use the short documentation path in `CONTRIBUTING.md`. Check the affected text and publication rules, fill in Claim and Evidence and let CI run the subsystem suite. Skip the post-CI comment.

Read [the evidence guide](../../../docs/evidence.md) and [the verification guide](../../../verification/README.md). Pick the checks that cover the change. The three normal journeys are the warehouse replay controls, the valid and invalid bin changes, and Robot picking followed by Robot zone.

## Launch and readiness

Follow the [subsystem skill](../extend-subsystem/SKILL.md) and run `npm run verify:subsystems` for changes outside the short documentation path. Record the consumer results for changed boundaries.

Prepare the synthetic datasets and build the app using [the quick start](../../../README.md). Serve the candidate build on localhost. For the milestone browser check, use the guide's scripts to stage synthetic cases in a scratch copy. The warehouse is ready when a canvas and the Replay position slider are visible.

## Drive and record

- For replay changes, use the headless parity test and the browser controls. Save the expected and observed checkpoints against the candidate commit.
- For contract changes, run the schema and warehouse contract tests. Use a destination with sufficient opening stock for the moved pick. Check that the browser shows the new bin and rejects a shortfall before saving. Report the exact source ID and replay balance.
- For robot changes, run the generator, AMR replay, and model tests. In the browser, select Robot picking and Robot zone, then confirm the fleet readout and scene load.
- For equipment composition, verify the handoff, fault, and recovery in the standalone and mixed layouts. For model placement, verify that the viewer loaded the requested GLB and capture the rendered asset at its configured location.

Keep screenshots and the trace in a separate evidence directory. A failed journey stays failed until the same promised behavior passes. Report the exact build, fixture, and any check that could not run.

## Cleanup

For changes outside the short documentation path, wait for CI to finish and confirm the head SHA. Follow the [definition of done](../../../CONTRIBUTING.md#definition-of-done-for-every-pull-request). The maintainer owns the verification comment. When authorized by that maintainer, post the change and tested SHA in the PR conversation. Link hosted checks, distinguish local observations and explain skips, failures or gaps. Update the same comment after a push, base change or rerun. Verify the posted comment against the current head and check results before merging. If you cannot post, return the draft and leave the step open.

Stop the local server and browser you started. Keep the observations and trace after cleanup. Put temporary contract fixtures in the scratch build so they never enter the distribution.

## Publication review

Inspect the staged diff and run `npm run verify:publication` before pushing. Follow `docs/publication.md`. Stop on unknown provenance. Never refresh hashes just to pass a check. Report the result and any limits without disclosing private inputs.
