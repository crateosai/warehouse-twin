<!-- For README.md, CONTRIBUTING.md or Markdown under docs/ only, keep the first two lines. Include your checks and any limits in Evidence. No follow-up comment is required. -->

- **Claim** <!-- What changes for the reader or user? -->
- **Evidence** <!-- What did you check and observe? -->

<!-- For all other changes, complete the remaining fields and follow CONTRIBUTING.md. -->
- **Limits** <!-- What is estimated, missing, simulated or untested? -->
- **Negative test** <!-- Which misleading conclusion or failure did you rule out? -->

- [ ] I ran `npm run verify:publication` and checked the [publication rules](../docs/publication.md). I documented the source and redistribution rights of changed inputs.
- [ ] I checked the affected subsystem contracts and [evidence rules](../docs/evidence.md). I included compatibility results and linked any relevant browser evidence.
- [ ] After CI finished, I updated the [verification comment](../CONTRIBUTING.md#definition-of-done-for-every-pull-request) for this revision.

### Scope

Link the issue or proposal for features. Explain how another warehouse can use the change.

### Maintainer check before merge

- [ ] Classified under GOVERNANCE.md. Linked the two scope decisions when required.
- [ ] Reviewed the actual diff and trust boundaries. Confirmed the current independent approval and resolved objections.

- [ ] Required checks passed on the current head commit.
- [ ] The verification comment names that same commit and links the latest CI run. If the head changed or CI ran again, request an update before merging.
