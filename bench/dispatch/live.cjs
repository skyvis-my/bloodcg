// Instrument a temporary bundle, leaving the upstream source and test assertions intact.
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {createRequire}=require('node:module');
const dep=createRequire(path.resolve(__dirname,'../../tools/dispatch/package.json'));
const ts=dep('typescript'),esbuild=dep('esbuild'),Mocha=dep('mocha');
const {analyze}=require('../../tools/dispatch/dispatch.cjs');
const root=path.resolve(process.argv[2],'src/vs/base');
const suites=['linkedList','map','prefixTree','buffer'];
const tests=suites.map(n=>path.join(root,'test/common',n+'.test.ts'));
const sources=suites.map(n=>path.join(root,'common',n+'.ts'));

const temp=fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(),'bloodcg-tests-')));
if(process.argv[3]&&process.argv[4]){
  function scenario(name,file,body){
    const source=path.resolve(file);
    const driver=path.join(temp,name+'.test.ts');
    fs.writeFileSync(driver,'import assert from "node:assert/strict";\nimport { '+name+' } from '+JSON.stringify(path.relative(temp,source.slice(0,-3)))+';\n'+body);
    tests.push(driver);
    sources.push(source);
    suites.push(name);
  }
  scenario('ManualPromise',path.join(process.argv[3],'packages/isomorphic/manualPromise.ts'),`
    test('resolve through an alias',async()=>{
      const p=new ManualPromise<number>();
      const alias=p;
      assert.equal(p.isDone(),false);
      alias.resolve(42);
      assert.equal(p.isDone(),true);
      assert.equal(await p,42);
    });
  `);
  scenario('BinaryHeap',path.join(process.argv[4],'packages/common/src/binary-heap.ts'),`
    test('heap ordering and removal',()=>{
      const h=new BinaryHeap<number>(x=>x);
      h.push(7);
      h.push(2);
      h.push(4);
      h.remove(4);
      assert.equal(h.size(),2);
      assert.equal(h.pop(),2);
      assert.equal(h.pop(),7);
    });
  `);
}
const files=[...tests,...sources];
const methods=new WeakMap(),observations=new Map();
globalThis.__bcRegister=(type,key,target)=>{
  const method=Object.getOwnPropertyDescriptor(type.prototype,key)?.value;
  if(typeof method==='function')methods.set(method,target);
};
globalThis.__bcReceiver=(object,site,key)=>{
  const target=methods.get(object[key]);
  if(target){
    if(!observations.has(site))observations.set(site,new Set());
    observations.get(site).add(target);
  }
  return object;
};
function instrument(file){
  const text=fs.readFileSync(file,'utf8'), sf=ts.createSourceFile(file,text,ts.ScriptTarget.Latest,true);
  const edits=[],id=files.indexOf(file);
  function visit(n){
    if(tests.includes(file)&&ts.isCallExpression(n)&&ts.isPropertyAccessExpression(n.expression)){
      const e=n.expression,receiver=e.expression;
      if(ts.isIdentifier(receiver)&&!e.questionDotToken){
        const at=receiver.getStart(sf),site=id+':'+Buffer.byteLength(text.slice(0,at));
        edits.push([at,receiver.end,'globalThis.__bcReceiver('+receiver.text+',"'+site+'","'+e.name.text+'")']);
      }
    }
    if(sources.includes(file)&&ts.isClassDeclaration(n)&&n.name){
      for(const m of n.members){
        if(!ts.isMethodDeclaration(m)||!m.body||!ts.isIdentifier(m.name))continue;
        const line=sf.getLineAndCharacterOfPosition(m.name.getStart(sf)).line+1;
        edits.push([n.end,n.end,'\nglobalThis.__bcRegister('+n.name.text+',"'+m.name.text+'","'+id+':'+line+'");']);
      }
    }
    ts.forEachChild(n,visit);
  }
  visit(sf);
  return edits.sort((a,b)=>b[0]-a[0]).reduce((s,[a,b,v])=>s.slice(0,a)+v+s.slice(b),text);
}
async function run(){
  const outfile=path.join(temp,'suite.cjs');
  await esbuild.build({stdin:{contents:tests.map(p=>'import '+JSON.stringify(p)).join(';'),resolveDir:temp},
    platform:'node',format:'cjs',bundle:true,outfile,plugins:[{name:'trace',setup(build){
      build.onLoad({filter:/\.ts$/},({path:p})=>files.includes(p)?{contents:instrument(p),loader:'ts'}:undefined);
    }}]});
  const mocha=new Mocha({ui:'tdd',reporter:'dot'});
  mocha.addFile(outfile);
  const stats=await new Promise((resolve,reject)=>{
    const runner=mocha.run(fails=>fails?reject(Error(fails+' failed tests')):resolve(runner.stats));
  });
  const program=ts.createProgram(files,{noLib:true,types:[],module:ts.ModuleKind.ESNext,moduleResolution:ts.ModuleResolutionKind.Bundler});
  const checker=program.getTypeChecker(), signatures=new Set();
  tests.forEach((file,id)=>{
    const sf=program.getSourceFile(file);
    function visit(n){
      if(ts.isCallExpression(n)){
        const site=id+':'+Buffer.byteLength(sf.text.slice(0,n.expression.getStart(sf)));
        const d=observations.has(site)&&checker.getResolvedSignature(n)?.declaration;
        if(d?.body&&d.name){
          const src=d.getSourceFile();
          const target=files.indexOf(src.fileName)+':'+(src.getLineAndCharacterOfPosition(d.name.getStart(src)).line+1);
          signatures.add(site+'>'+target);
        }
      }
      ts.forEachChild(n,visit);
    }
    visit(sf);
  });
  const independent=new Map();
  require('../../tools/dispatch/flow.cjs').analyze(files,tests.map((_,file)=>({file})),
    r=>independent.set(r.file+':'+r.offset,new Set(r.possible.map(p=>p.file+':'+p.line))));
  const predicted=new Map();
  analyze(files,tests.map((_,file)=>({file,offsets:[...observations.keys()].filter(s=>s.startsWith(file+':')).map(s=>Number(s.split(':')[1]))})),
    r=>predicted.set(r.file+':'+r.offset,r.possible.map(p=>p.file+':'+p.line)));
  const report={suites,bySuite:{},signatureCount:signatures.size,signatureHits:0,passed:stats.passes,failed:stats.failures,pending:stats.pending,sites:observations.size,observed:0,covered:0,possible:0,misses:[]};
  for(const [site,actual] of observations){
    const name=suites[Number(site.split(':')[0])];
    const row=report.bySuite[name]??={observed:0,flow:0,flowCandidates:0,typescript:0,companion:0};
    const flow=independent.get(site)||new Set();
    row.flowCandidates+=flow.size;
    const candidates=predicted.get(site)||[];
    report.possible+=candidates.length;
    for(const target of actual){
      report.observed++;
      row.observed++;
      if(flow.has(target))row.flow++;else (row.misses??=[]).push({site,target});
      if(signatures.has(site+'>'+target))row.typescript++;
      if(candidates.includes(target))row.companion++;
      if(signatures.has(site+'>'+target))report.signatureHits++;
      if(candidates.includes(target))report.covered++;else report.misses.push({site,target,candidates});
    }
  }
  if(!report.observed)throw Error('No method observations');
  console.log(report);
  fs.writeFileSync(path.join(__dirname,'expanded.json'),JSON.stringify(report,null,2)+'\n');
}
run().finally(()=>fs.rmSync(temp,{recursive:true,force:true})).catch(e=>{console.error(e);process.exitCode=1;});
