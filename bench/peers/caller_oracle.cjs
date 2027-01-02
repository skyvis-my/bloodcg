// Score cross-file bare calls through named relative imports, without loading project dependencies.
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const ts = require("typescript");

const root = process.argv[2];
const names = execFileSync("git", ["-C", root, "ls-files", "-z"], { encoding: "utf8" })
  .split("\0").filter((file) => /\.[cm]?tsx?$/.test(file) && !/\.d\.[cm]?ts$/.test(file));
const files = new Set(names.map((file) => path.join(root, file)));
const program = ts.createProgram([...files], {
  noLib: true, types: [], jsx: ts.JsxEmit.ReactJSX,
  module: ts.ModuleKind.ESNext, moduleResolution: ts.ModuleResolutionKind.Bundler,
});
const checker = program.getTypeChecker();
const targets = new Map();

function targetFor(symbol) {
  const specifier = symbol?.declarations?.find(ts.isImportSpecifier);
  if (!specifier || !specifier.parent.parent.parent.moduleSpecifier.text.startsWith(".")) return;
  const declaration = checker.getAliasedSymbol(symbol).valueDeclaration;
  if (!declaration || !files.has(declaration.getSourceFile().fileName)) return;
  const functionValue = ts.isVariableDeclaration(declaration) && declaration.initializer &&
    (ts.isArrowFunction(declaration.initializer) || ts.isFunctionExpression(declaration.initializer));
  if ((!ts.isFunctionDeclaration(declaration) && !functionValue) ||
      !declaration.name || !ts.isIdentifier(declaration.name)) return;
  const file = path.relative(root, declaration.getSourceFile().fileName);
  const name = declaration.name.text;
  const key = JSON.stringify([file, name]);
  if (!targets.has(key)) targets.set(key, { file, name, direct: new Set(), aliased: new Set(), unused: new Set() });
  return targets.get(key);
}

for (const file of files) {
  const source = program.getSourceFile(file);
  if (!source) throw Error(`Missing source ${file}`);
  const caller = path.relative(root, file);
  const imports = new Map();
  const used = new Set();
  for (const statement of source.statements) {
    if (!ts.isImportDeclaration(statement) || statement.importClause?.isTypeOnly) continue;
    const bindings = statement.importClause?.namedBindings;
    if (!bindings || !ts.isNamedImports(bindings)) continue;
    for (const element of bindings.elements) {
      if (element.isTypeOnly) continue;
      const symbol = checker.getSymbolAtLocation(element.name);
      const target = targetFor(symbol);
      if (target && target.file !== caller) imports.set(symbol, target);
    }
  }
  function visit(node) {
    if (ts.isImportDeclaration(node)) return;
    if (ts.isIdentifier(node)) {
      const symbol = checker.getSymbolAtLocation(node);
      const target = imports.get(symbol);
      if (target) {
        used.add(symbol);
        if (ts.isCallExpression(node.parent) && node.parent.expression === node) {
          (node.text === target.name ? target.direct : target.aliased).add(caller);
        }
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
  for (const [symbol, target] of imports) {
    if (!used.has(symbol)) target.unused.add(caller);
  }
}

const rows = [...targets.values()].filter((target) => target.direct.size || target.aliased.size);
const nameCounts = new Map();
for (const {name} of targets.values()) nameCounts.set(name, 1 + (nameCounts.get(name) ?? 0));
const eligible = rows.filter(({name}) => nameCounts.get(name) === 1);
const result = eligible.map(({file, name, direct, aliased, unused}) => ({
  file, name, direct: [...direct].sort(), aliased: [...aliased].sort(),
  unused: [...unused].filter((caller) => !direct.has(caller) && !aliased.has(caller)).sort(),
}));
process.stdout.write(JSON.stringify({ compiler: ts.version, files: files.size, eligible: result }));
