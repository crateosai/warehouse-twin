import { agentBrief, catalog, helpVersion, matchesGuide } from '../app/src/help.ts'

const args = process.argv.slice(2)
const json = args.includes('--json')
const [command = 'list', ...words] = args.filter((arg) => arg !== '--json')
const query = words.join(' ')
if (command === 'list' ? words.length : !['search', 'show'].includes(command) || !query) {
  console.error('Usage: npm run -s guide -- list | search <words> | show <id> [--json]')
  process.exitCode = 2
} else {
  const results = catalog.filter((topic) =>
    command === 'show' ? topic.target === query : matchesGuide(topic, query),
  )
  if (json) console.log(JSON.stringify({ version: helpVersion, guides: results }))
  else if (command === 'show' && results.length) console.log(agentBrief(results[0], results[0].screen))
  else for (const topic of results) console.log([topic.target, topic.screen, topic.title].join('\t'))
  if (!results.length) {
    if (!json) console.error('No matching guides. Run npm run -s guide -- list')
    process.exitCode = 1
  }
}
