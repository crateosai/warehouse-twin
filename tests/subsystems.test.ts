import { readdirSync, readFileSync } from 'node:fs'
import { isBuiltin } from 'node:module'
import { dirname, relative, resolve, sep } from 'node:path'
import ts from 'typescript'
import { expect, it } from 'vitest'
import { createComponentRegistry } from '../app/src/contracts/component-registry'
import { conveyor } from '../app/src/contracts/conveyor'
import { EVENT_TYPES } from '../app/src/contracts/replay'
import { buildOwnership, FLOWS } from '../app/src/flows'

const source = resolve(import.meta.dirname, '../app/src')
const allowed = {
  contracts: new Set(['contracts']),
  config: new Set(['config', 'contracts']),
  runtime: new Set(['runtime', 'flows', 'config', 'contracts']),
  flows: new Set(['flows', 'contracts', 'config']),
  datasource: new Set(['datasource', 'contracts', 'csv-parse/browser/esm/sync', 'fflate']),
  live: new Set(['live', 'config', 'contracts', 'datasource', 'scene', 'ui', 'react', 'lucide-react']),
}

function referencedModules(path: string): string[] {
  const modules: string[] = []
  const text = readFileSync(path, 'utf8')
  const input = ts.createSourceFile(path, text, ts.ScriptTarget.Latest)
  const visit = (node: ts.Node) => {
    if ((ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) && node.moduleSpecifier) {
      if (ts.isStringLiteral(node.moduleSpecifier)) modules.push(node.moduleSpecifier.text)
    }
    if (ts.isImportTypeNode(node) && ts.isLiteralTypeNode(node.argument) && ts.isStringLiteral(node.argument.literal)) {
      modules.push(node.argument.literal.text)
    }
    if (ts.isCallExpression(node) && (node.expression.kind === ts.SyntaxKind.ImportKeyword ||
        (ts.isIdentifier(node.expression) && node.expression.text === 'require'))) {
      const [specifier] = node.arguments
      modules.push(specifier && ts.isStringLiteralLike(specifier) ? specifier.text : '<computed import>')
    }
    ts.forEachChild(node, visit)
  }
  visit(input)
  return modules
}

it('enforces one-way dependencies for contracts, ingestion, flows, and headless replay', () => {
  const violations: string[] = []
  for (const [folder, dependencies] of Object.entries(allowed)) {
    const root = resolve(source, folder)
    for (const file of readdirSync(root, { recursive: true }).filter(name => /\.[cm]?tsx?$/.test(name))) {
      const path = resolve(root, file)
      for (const ref of referencedModules(path)) {
        const target = ref.startsWith('.') ? relative(source, resolve(dirname(path), ref)) : ref.replace(/^@\//, '')
        const group = target.split(/[\\/]/)[0]
        const siblingFlow = folder === 'flows' && group === 'flows' && file !== 'index.ts' &&
          !/^flows[\\/]shared(?:\.[cm]?tsx?)?$/.test(target)
        if ((!dependencies.has(group) && !dependencies.has(target)) || siblingFlow) {
          violations.push(`${folder}${sep}${file} imports ${ref}`)
        }
      }
    }
  }
  expect(violations).toEqual([])
})

it('keeps the live gateway independent of browser and replay internals', () => {
  const root = resolve(source, '..', '..')
  const gateway = resolve(root, 'gateway')
  const violations: string[] = []
  for (const file of readdirSync(gateway, { recursive: true }).filter(name => /\.[cm]?tsx?$/.test(name))) {
    const path = resolve(gateway, file)
    for (const ref of referencedModules(path)) {
      if (ref.startsWith('.') && /^(?:gateway|app\/src\/contracts)(?:\/|$)/.test(relative(root, resolve(dirname(path), ref)).replaceAll(sep, '/'))) {
        continue
      }
      if (!isBuiltin(ref)) violations.push(`${relative(root, path)} imports ${ref}`)
    }
  }
  expect(violations).toEqual([])
})

it('assigns every event to one replay flow and rejects competing registrations', () => {
  expect(new Set(buildOwnership(FLOWS).keys())).toEqual(new Set(EVENT_TYPES))
  expect(() => buildOwnership(FLOWS.slice(1))).toThrow(/missing an owner/)
  expect(() => buildOwnership([...FLOWS, FLOWS[0]])).toThrow(/Flow registry conflict/)
  expect(() => createComponentRegistry([conveyor, conveyor])).toThrow('Duplicate component kind conveyor')
  expect(() => createComponentRegistry([conveyor, { ...conveyor, kind: 'other' }])).toThrow('Duplicate component event CONVEY')
})

it('keeps component IDs and kinds stable through registration', () => {
  const registry = createComponentRegistry([{
    kind: 'fixture', events: [],
    read: () => ({ id: 'replacement', kind: 'fixture', eventProblem: () => undefined, withMotion: event => event }),
  }])

  expect(() => registry.read([{ id: 'original', kind: 'fixture' }], {})).toThrow('component original: reader changed its ID or kind')
})
