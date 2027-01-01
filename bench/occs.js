// Classify every occurrence of each name in a corpus by syntactic role, using the
// TypeScript parser. Usage: TS_DIR=<dir with node_modules/typescript> \
//   node occs.js <corpus> <name> [<name> ...]
// TS_DIR is the directory holding node_modules/typescript.
// Emits one JSON object on stdout.
const ts = require(require('path').join(process.env.TS_DIR || '/tmp/tsparse',
  'node_modules', 'typescript'))
const fs = require('fs')
const path = require('path')

const corpus = process.argv[2]
const names = new Set(process.argv.slice(3))
const EXT = new Set(['.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs'])

function walk(dir, out) {
  let ents
  try { ents = fs.readdirSync(dir, { withFileTypes: true }) } catch (e) { return }
  for (const e of ents) {
    if (e.name === '.git' || e.name === 'node_modules') continue
    const p = path.join(dir, e.name)
    if (e.isDirectory()) walk(p, out)
    else if (EXT.has(path.extname(e.name))) out.push(p)
  }
}

function declares(bn, name) {
  if (!bn) return false
  if (ts.isIdentifier(bn)) return bn.text === name
  if (ts.isObjectBindingPattern(bn) || ts.isArrayBindingPattern(bn)) {
    return bn.elements.some((el) => declares(el.name, name))
  }
  return false
}

function shadowed(node, name) {
  let n = node.parent
  while (n) {
    if (ts.isFunctionLike(n)) {
      for (const prm of n.parameters || []) if (declares(prm.name, name)) return true
    }
    if (ts.isBlock(n) && !ts.isSourceFile(n)) {
      for (const st of n.statements) {
        if (st.pos > node.pos) break
        if (ts.isVariableStatement(st)) {
          for (const d of st.declarationList.declarations) if (declares(d.name, name)) return true
        }
        if ((ts.isFunctionDeclaration(st) || ts.isClassDeclaration(st) ||
             ts.isEnumDeclaration(st)) && st.name && st.name.text === name) return true
      }
    }
    if (ts.isForStatement(n) || ts.isForOfStatement(n) || ts.isForInStatement(n)) {
      const init = n.initializer
      if (init && ts.isVariableDeclarationList(init)) {
        for (const d of init.declarations) if (declares(d.name, name)) return true
      }
    }
    n = n.parent
  }
  return false
}

function inJsxTag(node, parent) {
  let cur = node
  for (let i = 0; i < 4 && cur; i++) {
    const p = cur.parent
    if (!p) return false
    if (ts.isJsxOpeningElement(p) || ts.isJsxSelfClosingElement(p)) {
      return cur === p.tagName || (ts.isPropertyAccessExpression(p.tagName) &&
        (cur === p.tagName.expression || cur === p.tagName.name))
    }
    cur = p
  }
  return false
}

function roleOf(node) {
  const p = node.parent
  if (!p) return 'other'
  if (inJsxTag(node, p)) return 'jsx-tag'
  switch (p.kind) {
    case ts.SyntaxKind.CallExpression:
    case ts.SyntaxKind.NewExpression:
      if (p.expression === node) return 'call'
      break
    case ts.SyntaxKind.PropertyAccessExpression:
      if (p.name === node) return 'member-name'
      break
    case ts.SyntaxKind.PropertyAssignment:
      if (p.name === node) return 'object-key'
      break
    case ts.SyntaxKind.ShorthandPropertyAssignment:
      return 'value-ref'
    case ts.SyntaxKind.MethodDeclaration:
    case ts.SyntaxKind.PropertyDeclaration:
    case ts.SyntaxKind.PropertySignature:
    case ts.SyntaxKind.MethodSignature:
    case ts.SyntaxKind.GetAccessor:
    case ts.SyntaxKind.SetAccessor:
    case ts.SyntaxKind.EnumMember:
      if (p.name === node) return 'decl-member'
      break
    case ts.SyntaxKind.Parameter:
      if (p.name === node) return 'decl-param'
      break
    case ts.SyntaxKind.VariableDeclaration:
      if (p.name === node) return 'decl-var'
      break
    case ts.SyntaxKind.FunctionDeclaration:
    case ts.SyntaxKind.ClassDeclaration:
    case ts.SyntaxKind.InterfaceDeclaration:
    case ts.SyntaxKind.TypeAliasDeclaration:
    case ts.SyntaxKind.EnumDeclaration:
    case ts.SyntaxKind.ModuleDeclaration:
      if (p.name === node) return 'decl'
      break
    case ts.SyntaxKind.ImportSpecifier:
      if (p.propertyName === node) return 'import-ref'
      if (p.name === node) return 'decl-import'
      break
    case ts.SyntaxKind.ImportClause:
    case ts.SyntaxKind.NamespaceImport:
      if (p.name === node) return 'decl-import'
      break
    case ts.SyntaxKind.ExportSpecifier:
      return 'export-ref'
    case ts.SyntaxKind.JsxAttribute:
      if (p.name === node) return 'jsx-attr'
      break
    case ts.SyntaxKind.TypeReference:
      if (p.typeName === node) return 'type-ref'
      break
    case ts.SyntaxKind.QualifiedName:
      if (p.right === node) return 'qualified-right'
      if (p.left === node) return 'value-ref'
      break
    case ts.SyntaxKind.BindingElement:
      if (p.propertyName === node) return 'object-key'
      if (p.name === node) return 'decl-binding'
      break
    case ts.SyntaxKind.LabeledStatement:
    case ts.SyntaxKind.BreakStatement:
    case ts.SyntaxKind.ContinueStatement:
      return 'label'
  }
  return 'value-ref'
}

const files = []
walk(corpus, files)
const out = {}
for (const nm of names) out[nm] = []

for (const fp of files) {
  let text
  try { text = fs.readFileSync(fp, 'utf8') } catch (e) { continue }
  const sf = ts.createSourceFile(fp, text, ts.ScriptTarget.Latest, true,
    fp.endsWith('.tsx') || fp.endsWith('.jsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  const visit = (node) => {
    if ((ts.isIdentifier(node) || ts.isPrivateIdentifier(node)) && names.has(node.text)) {
      const lc = sf.getLineAndCharacterOfPosition(node.getStart(sf))
      const role = roleOf(node)
      out[node.text].push({
        file: fp, line: lc.line + 1, role: role,
        shadowed: role.startsWith('decl') ? false : shadowed(node, node.text),
      })
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
}

process.stdout.write(JSON.stringify(out))
