import { execFileSync, spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'

import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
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

it('reports incomplete handoff mappings without publishing partial output', async () => {
  const files = [
    new File(['synthetic plan content'], 'annex.png'),
    new File([
      'Transaction,ConfirmedUTC,PickBin,Article,Eaches,OpeningEachesAtBin\n' +
      'T-1,2026-11-03T13:01:00Z,B-07,BLUE,2,18\n',
    ], 'WMS picks.csv'),
  ]
  const zip = await buildAgentHandoff(files)
  const mapping = JSON.parse(readFileSync('verification/fixtures/annex-mapping.json', 'utf8'))
  mapping.archiveSha256 = createHash('sha256').update(zip).digest('hex')
  const dir = mkdtempSync(join(tmpdir(), 'handoff-mapping-'))
  try {
    const input = join(dir, 'input.zip'), review = join(dir, 'mapping.json'), output = join(dir, 'output')
    writeFileSync(input, zip)
    const build = (options: object | null, ...extra: string[]) => {
      writeFileSync(review, JSON.stringify(options))
      return spawnSync(process.execPath, ['scripts/build-handoff.mjs', input, review, output, ...extra], { encoding: 'utf8' })
    }
    expect(build(null).stderr).toContain('Mapping must be a JSON object')
    expect(build({ ...mapping, columns: {} }).stderr).toContain('Map six distinct columns')
    expect(build({ ...mapping, plan: { ...mapping.plan, boundsPx: Array(4).fill(null) } }).stderr).toContain('Invalid plan dimensions')
    const missing = build({ ...mapping, plan: undefined })
    expect(missing.status).toBe(1)
    expect(missing.stderr).toContain('Mapping requires a floor plan and a CSV column map')
    const extra = build(mapping, 'unquoted-path-fragment')
    expect(extra.status).toBe(1)
    expect(extra.stderr).toContain('Usage: npm run build:handoff')
    expect(existsSync(output)).toBe(false)
    const valid = build(mapping)
    expect(valid.status, valid.stderr).toBe(0)
    expect(JSON.parse(valid.stdout)).toMatchObject({ site: 'OSPREY', records: 1, closing: { 'B-07|BLUE': 16 } })
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
