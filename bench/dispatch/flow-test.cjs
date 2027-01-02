const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const root=fs.realpathSync(fs.mkdtempSync(path.join(require('node:os').tmpdir(),'flow-test-')));
const cli=path.resolve(__dirname,'../../tools/dispatch/dispatch.cjs');
try{
  fs.writeFileSync(path.join(root,'lib.ts'),`
    export function pass(x){return x;}
    export function call(fn){return fn();}
  `);
  const src=`import {pass as id,call} from './lib.ts';
function original(){return 'original'}
function replacement(){return 'replacement'}
const a={go:original};
const b={go:original};
const alias=id(a);
alias.go=replacement;
console.log(a.go());
console.log(b.go());
{const a=b; console.log(a.go());}
if(process.argv[2]) a.go=original;
console.log(a.go());
console.log(call(alias.go));`;
  fs.writeFileSync(path.join(root,'main.ts'),src);
  const run=(cmd,...args)=>execFileSync(cmd,args,{cwd:root,encoding:'utf8'}).trim().split('\n');
  run(path.resolve(process.argv[2]),'index',root);
  const rows=run('node',cli,'--flow','.bloodcg/index.bin','main.ts','lib.ts').map(s=>JSON.parse(s));
  const {indexFiles}=require(cli);
  const files=indexFiles(path.join(root,'.bloodcg/index.bin'));
  const requests=['main.ts','lib.ts'].map(name=>({file:files.indexOf(path.join(root,name))}));
  const manifest=path.join(root,'request.json');
  fs.writeFileSync(manifest,JSON.stringify({files,requests}));
  assert.deepEqual(run('node',cli,'--flow-manifest',manifest).map(JSON.parse),rows);
  const traces=[run('node','main.ts'),run('node','main.ts','branch')];
  for(const [i,line] of [8,9,10,12,3].entries()){
    const row=rows.find(r=>r.line===line&&['a.go','b.go','fn'].includes(r.expression));
    assert.deepEqual(new Set(row.possible.map(p=>p.name)),new Set(traces.map(t=>t[i])));
  }
}finally{fs.rmSync(root,{recursive:true,force:true});}
