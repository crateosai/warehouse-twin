<!-- For README.md, CONTRIBUTING.md or Markdown under docs/ only, keep the first two lines. Include your checks and any limits in Evidence. No follow-up comment is required. -->

- **Claim** <!-- What changes for the reader or user? -->
- **Evidence** <!-- What did you check and observe? -->

<!-- For all other changes, complete the remaining fields and follow CONTRIBUTING.md. -->
- **Limits** <!-- What is estimated, missing, simulated or untested? -->
- **Negative test** <!-- Which misleading conclusion or failure did you rule out? -->

- [ ] I ran `npm run verify:publication` and checked the [publication rules](../docs/publication.md). I documented the source and redistribution rights of changed inputs.
- [ ] I checked the affected subsystem contracts and [evidence rules](../docs/evidence.md). I included compatibility results and linked any relevant browser evidence.
- [ ] After CI finished, I updated the [verification comment](../CONTRIBUTING.md#definition-of-done-for-every-pull-request) for this revision.

### Maintainer check before merge

- [ ] Required checks passed on the current head commit.
- [ ] The verification comment names that same commit and links the latest CI run. If the head changed or CI ran again, request an update before merging.
