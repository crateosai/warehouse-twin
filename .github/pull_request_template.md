<!-- For README.md, CONTRIBUTING.md or Markdown under docs/ only, keep the first two lines. Include your checks and any limits in Evidence. No follow-up comment is required. -->

- **Claim** <!-- What changes for the reader or user? -->
- **Evidence** <!-- What did you check and observe? -->

<!-- For all other changes, complete the remaining fields and follow CONTRIBUTING.md. -->
- **Limits** <!-- What is estimated, missing, simulated or untested? -->
- **Negative test** <!-- Which misleading conclusion or failure did you rule out? -->

Describe the source and redistribution rights of any changed inputs. Share any test results or screenshots you have. Maintainers handle verification and the follow-up comment.

### Scope

Link the issue or proposal for features. Explain how another warehouse can use the change.

### Maintainer check before merge

- [ ] Confirmed all warehouse inputs are synthetic. Reviewed changed workflow and fixture hashes, screenshot contents and seven-day diagnostic retention.

- [ ] Classified under GOVERNANCE.md. Linked the two scope decisions when required.
- [ ] Reviewed the actual diff and trust boundaries. Confirmed independent approval or a recorded routine internal decision for this revision. Resolved objections.

- [ ] Ran publication and subsystem checks. Verified compatibility, redistribution rights and any affected browser journeys.
- [ ] Required checks passed on the current revision.
- [ ] Outside the short documentation path, we posted the [verification comment](../CONTRIBUTING.md#definition-of-done-for-every-pull-request) with the tested commit and CI links. We updated it after any push, base change or rerun.
