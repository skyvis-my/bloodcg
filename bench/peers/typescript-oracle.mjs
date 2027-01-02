import ts from 'typescript';
import {mkdtempSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join,resolve,basename} from 'node:path';
import {execFileSync} from 'node:child_process';
import assert from 'node:assert/strict';

const dir=mkdtempSync(join(tmpdir(),'bloodcg-ts-'));
const cli=(...args)=>execFileSync(resolve(process.argv[2]),args,{cwd:dir,encoding:'utf8'});
try {
  const cases=[['one.js','one.ts'],['two.jsx','two.tsx'],['three.mjs','three.mts'],['four.cjs','four.cts']];
  const entry=join(dir,'main.ts');
  writeFileSync(entry,cases.map(([spec])=>'import "./'+spec+'";').join('\n'));
  for(const [,file] of cases) writeFileSync(join(dir,file),'export function test(){return 0;}\n');
  const expected=cases.map(([spec])=>basename(ts.resolveModuleName('./'+spec,entry,
    {moduleResolution:ts.ModuleResolutionKind.NodeNext},ts.sys).resolvedModule.resolvedFileName));
  cli('index','.');
  const actual=cli('deps','main.ts').trim().split('\n').slice(1).map(x=>basename(x));
  assert.deepEqual(actual.sort(),expected.sort());
  console.log('Compiler agreement:',actual);
} finally {rmSync(dir,{recursive:true,force:true});}
