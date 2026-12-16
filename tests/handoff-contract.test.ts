import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { unzipSync } from 'fflate'
import { expect, it } from 'vitest'
import { buildAgentHandoff } from '../app/src/datasource/agent-handoff'

it('preserves distinct input bytes under colliding file names and rejects an unreviewed archive', async () => {
  const files = [new File(['first'], 'picks 1.csv'), new File(['second'], 'picks_1.csv')]
  const zip = await buildAgentHandoff(files)
  const entries = unzipSync(zip)
  const decode = (path: string) => new TextDecoder().decode(entries[path])
  const manifest = JSON.parse(decode('manifest.json'))
  expect(manifest.version).toBe(1)
  expect(manifest.files.map(({ path }: { path: string }) => decode(path))).toEqual(['first', 'second'])
  const dir = mkdtempSync(join(tmpdir(), 'handoff-'))
  try {
    const path = join(dir, 'input.zip')
    writeFileSync(path, zip)
    expect(() => execFileSync(process.execPath, [
      'scripts/build-handoff.mjs', path, 'verification/fixtures/annex-mapping.json', join(dir, 'output'),
    ], { stdio: 'pipe' })).toThrow(/Review these files first/)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
