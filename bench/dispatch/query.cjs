// Each worker receives only file names and source offsets.
const fs=require('node:fs'),path=require('node:path');
const dep=require('node:module').createRequire(path.resolve(__dirname,'../../tools/dispatch/package.json'));
const [engine,input,index]=process.argv.slice(2);
const {files,requests}=JSON.parse(fs.readFileSync(input));
const out={};
function record(file,offset,targets){
  out[file+':'+offset]=[...new Set(targets.map(t=>t.file+':'+t.line))];
}
if(engine==='flow'||engine==='companion'){
  const {indexFiles,analyze}=dep('./dispatch.cjs');
  const indexed=indexFiles(index);
  if(JSON.stringify(indexed)!==JSON.stringify(files))throw Error('Index manifest mismatch');
  (engine==='flow'?dep('./flow.cjs').analyze:analyze)(indexed,requests,r=>record(r.file,r.offset,r.possible));
}else{
  const morph=engine==='morph'?require('ts-morph'):null;
  const ts=morph?morph.ts:dep('typescript');
  const options={noLib:true,types:[],module:ts.ModuleKind.ESNext,moduleResolution:ts.ModuleResolutionKind.Bundler,allowJs:true,jsx:ts.JsxEmit.ReactJSX};
  const roots=files.filter(f=>/\.[cm]?[jt]sx?$/.test(f));
  let program;
  if(morph){
    const project=new morph.Project({compilerOptions:options,skipFileDependencyResolution:true});
    for(const file of roots)project.addSourceFileAtPath(file);
    program=project.getProgram().compilerObject;
  }else program=ts.createProgram(roots,options);
  const checker=program.getTypeChecker(),ids=new Map(files.map((f,i)=>[f,i]));
  for(const {file,offsets} of requests){
    const sf=program.getSourceFile(files[file]),wanted=new Set(offsets);
    const bom=fs.readFileSync(files[file]).subarray(0,3).toString('hex')==='efbbbf'?3:0;
    let last=0,bytes=bom;
    function visit(n){
      if(ts.isCallExpression(n)){
        const pos=n.expression.getStart(sf);
        bytes+=Buffer.byteLength(sf.text.slice(last,pos));
        last=pos;
        const offset=bytes;
        if(wanted.has(offset)){
          const d=checker.getResolvedSignature(n)?.declaration;
          const src=d?.getSourceFile();
          record(file,offset,d?.body&&d.name&&ids.has(src.fileName)?[{file:ids.get(src.fileName),line:src.getLineAndCharacterOfPosition(d.name.getStart(src)).line+1}]:[]);
        }
      }
      ts.forEachChild(n,visit);
    }
    visit(sf);
  }
}
process.stdout.write(JSON.stringify(out));
