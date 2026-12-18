# Contributing to Warehouse Twin

Use a synthetic dataset in bug reports, screenshots, and test fixtures. Include the revision, the smallest example that reproduces the issue, and the expected and observed results. Keep customer exports and facility layouts in approved private storage.

Follow the [security policy](SECURITY.md) to report a vulnerability privately.

## Before starting a feature

Check the [roadmap](docs/roadmap.md) and [governance policy](GOVERNANCE.md). A small fix can go straight to a PR. For new behavior, [open a proposal](https://github.com/crateosai/warehouse-twin/discussions/categories/ideas) and link the accepted issue before implementation. Give two facility configurations and identify the interface or module you would extend.

Maintainers use the [review playbook](docs/governance/review.md) and [release procedure](docs/governance/releases.md). Only a human maintainer can approve the final revision.

## Contribute with a coding agent

Clone or fork the repo, start your coding agent in the checkout, and point it at [AGENTS.md](AGENTS.md). Describe the warehouse problem, the equipment involved, and what you expect to see in a synthetic replay. Codex can use `$author-twin-asset`, and Claude Code can use `/author-twin-asset`. Any coding agent can follow the same [asset workflow](docs/asset-authoring.md) directly.

Ask for a small change with a synthetic example and verified results. Review the diff, then open a pull request from the branch or fork. Include the operator's use case, the behavior you verified, and a screenshot or a replay trace when the change is visible.

For a new layout, adapter, or equipment type, start with the [extension guide](docs/extending-twin.md). It lists the owning interfaces and the checks to include in the PR.

## Making a change

Use a Git checkout for contribution checks. The downloadable source ZIP supports running the demos but lacks the index and history these checks read.

For a change confined to `README.md`, `CONTRIBUTING.md` or Markdown under `docs/`, use the [short review](#definition-of-done-for-every-pull-request).

Use the [source quick start](README.md#run-from-source) to install dependencies and prepare the synthetic datasets. Keep changes within the owning [subsystem](docs/architecture.md) and run the checks that cover the change.

```sh
.venv/bin/python -m pip install --require-hashes -r generator/requirements-dev.txt
npm run typecheck
. .venv/bin/activate
npm run verify:subsystems
```

For viewer or replay changes, run the affected [browser journeys](verification/README.md). In the pull request, state what should happen, record how you checked it, and link the evidence. The [PR template](.github/pull_request_template.md) covers changes to data contracts, subsystem interfaces, and release artifacts.

Python 3.11 installs the runtime and development dependencies from hashed requirements. When updating them, resolve the complete dependency graph for supported systems, keep runtime pins in `requirements.txt` and include that file from `requirements-dev.txt`. Check both installs in a fresh environment with `--require-hashes` and run `python -m pip check`. Review license and input digest changes together.

## Subsystem contracts

Find the owner of a file before changing it. For example, run `npm run -s subsystems -- --file app/src/contracts/stock.ts`. Add `--json` for a machine-readable result. The [catalog](docs/subsystems.md) and the [agent skill](.agents/skills/extend-subsystem/SKILL.md) work with any editor.

Reuse configuration for a different layout or capacity. Give new behavior a small interface that another warehouse can use. Keep vendor fields in adapters and pass typed data between components. A reader should be able to use an export without running the viewer.

When a boundary changes, edit its catalog entry. For a new boundary, copy the seven fields from an existing entry and use a unique lowercase ID. List direct directories with trailing slashes or name individual files. Explicit files take precedence. A new subdirectory needs its own listing.

Describe the accepted input, output, consumer, assumptions and failure behavior. For exchanged data, link the schema and sample, specify versions, identifiers, units, time zone and ordering where relevant, and distinguish observations from simulated values. Explain how readers handle missing, duplicate or invalid data. Keep older fixtures readable or document a new version and migration.

Give **Check** a unique `path#test name`. Use the exact Vitest title or pytest function name. Read a real result through a consumer and assert a meaningful value. Exercise a failure case too. For example, verify a closing stock count from a ZIP and check what happens when the opening count is missing.

CI runs `npm run verify:subsystems` on every PR, including documentation changes. It checks ownership and required fields, runs Vitest and pytest, matches each named check against fresh results and runs the stock reader. Reviewers still need to judge whether the test proves the stated behavior.

## Changing the data contract

Keep existing version 1 bundles readable when adding optional fields. Update the [data contract](docs/data-contract.md), its schema, and the affected fixtures together. If a reader or writer must change to handle an existing field, propose a new contract version and explain how users can migrate. Include a fixture for the old format and a replay check for the new format.

## Definition of done for every pull request

**Public CI uses synthetic warehouse data only.** Before pushing, confirm the source of every warehouse input, including screenshots and examples embedded in code. Never use customer exports, real floor plans or production logs, even after removing names. Review fixture and workflow changes against [the public CI rules](docs/publication.md#public-ci). Check the actual screenshots and confirm diagnostic uploads expire after seven days. Maintainers record these checks with the PR evidence. If the source is uncertain, stop before uploading.

**Documentation only.** For the Markdown paths above, keep just **Claim** and **Evidence** in the PR description. Say what changed and how you checked the rendered text, links or commands. Mention any limits there. Run the publication check and let CI run the full suite. No follow-up comment is required.

**All other changes.** Confirm the [subsystem contracts](#subsystem-contracts) still match the change. For each affected boundary, identify its consumer, show the expected and observed output, and include failure and compatibility evidence. If behavior is unchanged, state why. The subsystem check must pass.

For data changes, follow the [input and output guide](docs/data-exchange.md). Run `npm run verify:contracts`. Show how a consumer reads the exported result and what happens when a field is missing or invalid.

Fill in the four evidence lines in the [PR template](.github/pull_request_template.md). Keep the bold labels and put each answer on the same line. Explain any item that does not apply. The Review evidence workflow selects the required fields from the changed paths and checks for answers. Reviewers decide whether the evidence supports the claim.

**Maintainers own verification.** Tell us what you tried and what you couldn’t check in the PR description. We’ll reproduce the behavior, run the remaining checks and handle routine fixes. We’ll ask you for help if we need context only you have. You don’t need to return after CI to summarize the results.

For changes that require all four fields, a maintainer posts a verification comment after CI finishes. Name the tested commit, link the hosted checks and describe what passed locally. Distinguish individual PR results from tests of several changes together. Explain failures, skips and remaining limits. Keep private data out of the comment.

After a push, base update or rerun, the maintainer checks the new results and updates the same comment. A missing or stale comment blocks the merge. The person merging confirms that the evidence covers the current revision, required checks passed and the PR has independent approval or a recorded [routine internal decision](GOVERNANCE.md#routine-review).

Use [the evidence guide](docs/evidence.md) for user-facing terms. Separate data origin from replay mode. Name the input, units, denominator, time window, coverage and assumptions for each metric. Keep conflicting events and show what remains unconfirmed. Include a negative example with missing or contradictory evidence. Check that the same limits reach the UI, Help, agent guidance, examples and exports.

Verify appearance, equipment behavior and accuracy at a real site separately. Avoid inferring cost, staffing needs or causal effects from activity alone. State the tested workload and environment for performance claims. For a documentation change, compare the instructions with the running entry point and identify a claim the evidence would rule out.

### Publication review for every pull request

Stage your changes and run `npm run verify:publication`. Follow the [release checks](docs/publication.md) for data, images, models, dependencies and archives. Include the result and the source of any new inputs in your review summary. A second reviewer must check changed inventory entries and publication rules.
