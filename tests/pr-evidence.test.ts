import { it, expect } from 'vitest'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

it('accepts shorter evidence only for prose changes and treats body text as data', () => {
  const dir = mkdtempSync(join(tmpdir(), 'twin-pr-'))
  const file = join(dir, 'event.json')
  const template = readFileSync('.github/pull_request_template.md', 'utf8')
  function check(body: string, paths: string[] = []) {
    const list = join(dir, 'files')
    writeFileSync(list, paths.join('\0'))
    writeFileSync(file, JSON.stringify({ pull_request: { body } }))
    return spawnSync(process.execPath, ['scripts/check-pr-evidence.mjs', list], {
      env: { ...process.env, GITHUB_EVENT_PATH: file },
    }).status
  }
  try {
    expect(check(template)).toBe(1)
    const filled = template
      .replace('**Claim**', '**Claim** Clarifies simulated routes.')
      .replace('**Evidence**', '**Evidence** Matched the Help labels.')
      .replace('**Limits**', '**Limits** No tracking data.')
      .replace('**Negative test**', '**Negative test** Checked the example has no observed tracks.')
    expect(check(filled)).toBe(0)
    const short = '- **Claim** Fix the startup command.\n- **Evidence** Ran it in a clean checkout.'
    expect(check(short, ['README.md', 'docs/setup.md'])).toBe(0)
    expect(check(template, ['README.md'])).toBe(1)
    expect(check(short)).toBe(1)
    for (const file of ['app/src/App.tsx', 'docs/example.png', 'SECURITY.md', '.github/workflows/verify.yml'])
      expect(check(short, ['docs/setup.md', file])).toBe(1)
    for (const empty of ['N/A', 'x', '[fill in]', '<!-- no answer -->'])
      expect(check(filled.replace('No tracking data.', empty))).toBe(1)
    expect(check(filled.replace('**Evidence**', '**Other**'))).toBe(1)
  } finally {
    rmSync(dir, { recursive: true })
  }
})
