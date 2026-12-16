import { execFileSync, spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { expect, it } from 'vitest'
import { agentBrief, guides } from '../app/src/help'

const command = 'scripts/guide.mjs'
function cli(...args: string[]) {
  return execFileSync(process.execPath, [command, ...args], { encoding: 'utf8' }).trim()
}

it('publishes the same tasks, evidence checks and resources to agents and the UI', () => {
  const catalog = Object.entries(guides).flatMap(([screen, topics]) =>
    topics.map((topic) => ({ screen, ...topic })),
  )
  expect(JSON.parse(cli('list', '--json'))).toEqual({ version: 1, guides: catalog })
  expect(new Set(catalog.map((topic) => topic.target)).size).toBe(catalog.length)
  for (const topic of catalog) {
    expect(topic.inputs).toBeTruthy()
    expect(topic.verify).toBeTruthy()
    for (const path of topic.resources) expect(existsSync(path), path).toBe(true)
  }
})

it('finds an import guide by operator language and returns a portable brief', () => {
  const {
    guides: [topic],
  } = JSON.parse(cli('search', 'Floor Plan', '--json'))
  expect(topic.target).toBe('warehouse-drop')
  expect(cli('show', topic.target)).toBe(agentBrief(topic, 'menu'))
  const unknown = spawnSync(process.execPath, [command, 'show', 'missing', '--json'], { encoding: 'utf8' })
  expect(unknown.status).toBe(1)
  expect(JSON.parse(unknown.stdout).guides).toEqual([])
})
