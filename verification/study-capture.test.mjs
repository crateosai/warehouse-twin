import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { captureStudyFrame } from './study-capture.mjs'

const timeout = Object.assign(new Error('stalled'), { name: 'TimeoutError' })
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')

test('retries the same frame and writes its PNG', async t => {
  const output = await mkdtemp(join(tmpdir(), 'study-'))
  t.after(() => rm(output, { recursive: true }))
  let calls = 0
  await captureStudyFrame(() => {
    if (++calls === 1) throw timeout
    return png
  }, output, 'carry.png')
  assert.equal(calls, 2)
  assert.deepEqual(await readFile(join(output, 'carry.png')), png)
})

test('blocks packaging on missing frames, browser errors or truncated data', async () => {
  for (const [error, attempts] of [[timeout, 3], [new Error('closed'), 1]]) {
    let calls = 0
    await assert.rejects(captureStudyFrame(() => {
      calls++
      throw error
    }, '', 'lower.png'), /Missing study evidence lower.png/)
    assert.equal(calls, attempts)
  }
  await assert.rejects(captureStudyFrame(() => png.subarray(0, -12), '', 'lower.png'), /Incomplete/)
})
