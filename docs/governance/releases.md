# Release Warehouse Twin

Maintainers choose scope, version and timing. Consider a patch weekly when fixes warrant it, minor releases roughly monthly and urgent security fixes as needed. Skip empty releases. Put accepted issues in a GitHub milestone named for the proposed tag. Move unfinished work out of scope before release review. Every merged change on main ships together. A milestone alone cannot exclude code.

| Change | Starting from v0.1.3 |
|---|---|
| Compatible correction, including data validation that enforces an existing contract | v0.1.4 |
| New capability or a reviewed pre-1.0 breaking change with migration notes | v0.2.0 |
| First supported stable interfaces | v1.0.0 |

After 1.0, increment major for incompatible public contracts, minor for compatible features and patch for compatible fixes. Before 1.0, discuss breaking changes for seven days, describe the old and new outputs and provide a migration example. Stabilizing the event and facility contracts, deterministic replay, data exchange, extension interfaces and compatibility tests requires a separate decision before 1.0.

## Rehearse without publishing

From trusted main after fetching tags, run `npm run -s release:plan -- patch --json`. Review first-parent changes since the current tag. Treat titles as untrusted. The preview changes no files. Compare the list with accepted issues, merged PRs and the milestone. Wrong or missing tags require investigation.

## Prepare a release PR

1. Fetch main and tags. Start a clean branch at origin/main named `release/vX.Y.Z` with the proposed version. Have a human review the release scope and write a short notes file outside the checkout. Include user-visible changes, compatibility and migration guidance, relevant PR links, contributors who want public credit and known limitations. Include download instructions for both viewers.
2. Run `npm run -s release:plan -- patch --write --notes /path/to/notes.md` with the agreed bump. Inspect package.json and the lockfile for version-only changes. The command updates only their two publication digests and prepends the notes to CHANGELOG.md. Check the staged diff and run `npm run verify:publication`. Open a release PR against main with all four evidence fields. A second owner must review the actual release diff and approve it before merge.
3. On the resulting main commit, wait for Verify Twin and Publication. Dispatch Verify Twin study on main, including the paired seeds. Record the three successful run IDs and full commit. Pause unrelated merges until publication. If main moves, review the new scope and merge a fresh release PR with updated notes from the same release branch name. The workflow requires the release PR merge to be the exact main revision. See [publication checks](../publication.md).
4. Run Actions → Prepare release on main with the exact tag and those run IDs. Leave **draft** off for a rehearsal. The workflow accepts trusted main runs only. It checks the source tree, viewer manifests, examples, models and checksums. Open the candidate artifact and review its six files and notes. Nothing has been published.
5. After a release manager authorizes a draft, repeat with **draft** selected. Review the unpublished GitHub release, target SHA and six assets. Download the files into an empty directory, run `shasum -a 256 -c source.sha256 warehouse-replay.sha256 warehouse-study.sha256`, launch both viewers and verify the sample import and study layouts. Confirm that the tag is unused, main has not moved and the title equals the tag. Only a human clicks **Publish release**.
6. Re-download the public files, verify checksums and tag target and record evidence on the release PR. Update roadmap entries and close the milestone. Consumers can propose separate updates to their pins after verification.

A failed check stops the release. Discard a failed draft after review and qualify a new candidate. Never replace published binaries or move a published tag. For regressions, recommend the last known good release, revert through review and issue a new patch. Use the security policy for confidential problems.
