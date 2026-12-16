import { writeSync } from 'node:fs'
import { ServerResponse } from 'node:http'
import { DatabaseSync } from 'node:sqlite'

const stage = process.env.TWIN_TEST_CRASH_STAGE
if (stage !== 'before-commit' && stage !== 'before-acknowledgement') {
  throw new Error('Select a recognized crash injection stage')
}

const openTransactions = new WeakSet()
const pendingJournalWrites = new WeakSet()
let journalCommitted = false

function crash() {
  writeSync(1, `Twin crash injection reached ${stage}\n`)
  process.kill(process.pid, 'SIGKILL')
}

const prepare = DatabaseSync.prototype.prepare
DatabaseSync.prototype.prepare = function (sql, ...args) {
  const statement = prepare.call(this, sql, ...args)
  if (!/^\s*INSERT\s+INTO\s+journal\b/i.test(sql)) return statement
  const database = this
  const run = statement.run
  statement.run = function (...params) {
    const result = run.apply(this, params)
    if (Number(result.changes) > 0) {
      if (!openTransactions.has(database)) throw new Error('Journal write occurred outside a tracked transaction')
      pendingJournalWrites.add(database)
      if (stage === 'before-commit') crash()
    }
    return result
  }
  return statement
}

const exec = DatabaseSync.prototype.exec
DatabaseSync.prototype.exec = function (sql, ...args) {
  const result = exec.call(this, sql, ...args)
  if (/^\s*BEGIN(?:\s+(?:DEFERRED|IMMEDIATE|EXCLUSIVE))?\s*;?\s*$/i.test(sql)) {
    openTransactions.add(this)
  } else if (/^\s*COMMIT\s*;?\s*$/i.test(sql)) {
    openTransactions.delete(this)
    if (pendingJournalWrites.delete(this)) journalCommitted = true
  } else if (/^\s*ROLLBACK\s*;?\s*$/i.test(sql)) {
    openTransactions.delete(this)
    pendingJournalWrites.delete(this)
  }
  return result
}

const writeHead = ServerResponse.prototype.writeHead
ServerResponse.prototype.writeHead = function (status, ...args) {
  if (stage === 'before-acknowledgement' && status === 200 && this.req.method === 'POST' &&
      this.req.url?.endsWith('/ingest')) {
    if (!journalCommitted || this.headersSent) throw new Error('Crash acknowledgement boundary was not reached')
    crash()
  }
  return writeHead.call(this, status, ...args)
}
