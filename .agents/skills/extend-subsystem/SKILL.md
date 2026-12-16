---
name: extend-subsystem
description: Use when changing a Twin subsystem, adding a reusable warehouse capability, reviewing a PR boundary or changing data another tool reads.
---

For changes limited to README.md, CONTRIBUTING.md or Markdown in docs/, use the short documentation path in CONTRIBUTING.md. For other changes, follow these steps.

1. From the repository root, run `npm run -s subsystems -- --file app/src/contracts/stock.ts --json` with the affected path. For a new file, look up a sibling or read the [catalog](../../../docs/subsystems.md). Identify the upstream producer and downstream reader.
2. Follow the [contribution rules](../../../CONTRIBUTING.md#subsystem-contracts). Try configuration first. Put new behavior behind the owning interface. Keep external names and units in adapters. If ownership changes, update the catalog before querying again.
3. Trace one synthetic example through the public interface. Write down what a reader can know and what remains unknown. For example, a missing opening count cannot establish a closing balance. Check the error path as well as the value.
4. Add or update a consumer test that reads the actual result. Check compatibility with an earlier fixture when changing a serialized format. Update the catalog's Check with the exact test name. Keep the contract, schema, sample and reader in sync.
5. Run `npm run verify:subsystems` and the [checks for the changed surface](../../../verification/README.md). Report affected IDs, compatibility, the observed result and any untested assumptions in the PR. Do not include private data.
