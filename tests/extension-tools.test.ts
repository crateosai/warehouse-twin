import { execFile } from 'node:child_process'
import { cp, mkdtemp, readdir, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { promisify } from 'node:util'
import { expect, it } from 'vitest'

const execute = promisify(execFile)

it('scaffolds a runnable component and preserves an existing output directory', async () => {
  const scratch = await mkdtemp(join(tmpdir(), 'twin-scaffold-test-'))
  try {
    const starter = join(scratch, '.local', 'starter')
    const args = ['scripts/scaffold-component.mjs', 'transfer-deck', starter]
    await execute(process.execPath, args)
    const files = ['README.md', 'fixture.json', 'transfer-deck.ts']
    expect((await readdir(starter)).sort()).toEqual(files)
    await expect(execute(process.execPath, args)).rejects.toThrow('EEXIST')
    expect((await readdir(starter)).sort()).toEqual(files)

    const contracts = join(scratch, 'contracts')
    await cp('app/src/contracts', contracts, { recursive: true })
    const component = join(contracts, 'transfer-deck.ts')
    await cp(join(starter, 'transfer-deck.ts'), component)
    const smoke = `
      import { readFileSync } from 'node:fs';
      import { pathToFileURL } from 'node:url';
      import { deepStrictEqual } from 'node:assert/strict';
      const [modulePath, fixturePath] = process.argv.slice(1);
      const { createTransferDeckModule } = await import(pathToFileURL(modulePath));
      const { component, handoffLocations } = JSON.parse(readFileSync(fixturePath, 'utf8'));
      const instance = createTransferDeckModule.read(component.id, component, handoffLocations);
      deepStrictEqual(instance.belts[0].path, component.path);
    `
    await execute(process.execPath, ['--input-type=module', '--eval', smoke, component, join(starter, 'fixture.json')])
  } finally {
    await rm(scratch, { recursive: true, force: true })
  }
})
