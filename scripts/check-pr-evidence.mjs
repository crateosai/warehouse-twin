import { readFileSync } from 'node:fs'

const body = JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH, 'utf8')).pull_request.body ?? ''
const lines = body
  .replace(/<!--[\s\S]*?-->/g, '')
  .split(/\r?\n/)
  .map((line) => line.trim())
const paths = process.argv[2] ? readFileSync(process.argv[2], 'utf8').split('\0').filter(Boolean) : []
const docsOnly = paths.length > 0 && paths.every(path =>
  /^(README\.md|CONTRIBUTING\.md|docs\/[^\n]+\.md)$/.test(path),
)
const fields = docsOnly ? ['Claim', 'Evidence'] : ['Claim', 'Evidence', 'Limits', 'Negative test']
for (const field of fields) {
  const prefix = '- **' + field + '** '
  const answer = lines
    .find((line) => line.startsWith(prefix))
    ?.slice(prefix.length)
    .trim()
  if (
    !answer ||
    !/[\p{L}\p{N}].*[\p{L}\p{N}]/u.test(answer) ||
    /^(?:n\/?a|none|todo|tbd|not applicable|\[fill in\]|placeholder|x+)[. !-]*$/i.test(answer)
  ) {
    console.error('Complete the PR field ' + field + ' or explain why it does not apply. See CONTRIBUTING.md.')
    process.exitCode = 1
  }
}
