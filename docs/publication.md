# Preparing a public release

Start with the [release manager workflow](governance/releases.md) for version review and publication. The commands below reproduce the standard package locally.

Stage only the files you intend to share. Run `npm run verify:publication` before pushing. It reads the Git index, so stage corrections before rerunning it. The Publication workflow also runs Gitleaks with redacted output. A check on a pull request runs **after** the push. Keep confidential work in a separate private repository.

## Review changed inputs

Review [the input inventory](public-inputs.json) alongside the diff. Each entry gives a category and the file’s SHA-256. Use `shasum -a 256 path/to/file` after review. A matching digest identifies bytes. It cannot establish permission to publish them.

- Inspect model sources and embedded textures, open every changed image, and check metadata, labels and visible screens. Record origins and redistribution rights in [asset provenance](asset-provenance.md).
- Recreate fixtures from synthetic inputs. Check identifiers, locations and event text, including compressed records. Never substitute a renamed site export.
- Check package sources, licenses and notices when changing dependencies. Inspect the viewer’s generated third-party notices.
- Review changes to the scanner, inventory, build scripts and workflows independently. Keep private terms, restricted logs and review notes outside the checkout. Never pass a confidential list to code from a pull request.

## Check the release itself

Start with a fresh Git checkout of the approved revision. Follow the [source setup](../README.md#run-from-source) to generate the demo. Install the [development requirements](../CONTRIBUTING.md#making-a-change) and activate the environment. Use an empty parent directory for the release files.

```sh
npm run verify:publication
npm run verify:subsystems
npm run build
python3.11 scripts/package-replay.py ../warehouse-replay.zip > ../warehouse-replay.sha256
python3.11 scripts/verify_release.py ../warehouse-replay.zip "$(git rev-parse HEAD)"
(cd .. && shasum -a 256 -c warehouse-replay.sha256)
```

Ship `warehouse-replay.zip` and `warehouse-replay.sha256` alongside `source.zip` and `source.sha256` from the same reviewed commit. To create the source pair in a clean checkout, run the following commands.

```sh
git archive --format=zip --prefix=warehouse-twin/ HEAD -o ../source.zip
(cd .. && shasum -a 256 source.zip > source.sha256 && shasum -a 256 -c source.sha256)
```

The verification script checks ZIP contents and compares the archive byte for byte with a second package from the same build. Pass the same option to both scripts for a live or study build. A separate reviewer should check the source and expanded distribution against local restricted terms and inspect the rendered result. Record checksums outside the archive.

For an initial public release, export only the reviewed tree to an empty repository with a fresh root commit. Inspect all refs, author details, links and the exact files to upload. Keep planning documents, issues, logs, historical artifacts and promotional media separate. Require the Publication check and reviewer approval before merging. If a credential escaped, revoke it immediately and notify maintainers privately.
