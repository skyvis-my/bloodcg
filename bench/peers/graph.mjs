import path from 'node:path';
const name=process.argv[2], m=await import(name), entry='unit0.js', edges=new Set(), files=new Set();
function add(a,bs){
  a=path.basename(a); files.add(a);
  for(const b of bs) if(b) edges.add(a+'>'+path.basename(b));
}
switch(name){
case 'madge':
  for(const [a,b] of Object.entries((await m.default(entry)).obj())) add(a,b);
  break;
case 'dependency-cruiser':
  for(const x of (await m.cruise([entry],{})).output.modules) add(x.source,x.dependencies.map(d=>d.resolved));
  break;
case 'dpdm':
  for(const [a,b] of Object.entries(await m.parseDependencyTree(entry,{}))) add(a,b.map(x=>x.id));
  break;
case 'skott':
  for(const x of Object.values((await m.default({entrypoint:entry})).getStructure().graph)) add(x.id,x.adjacentTo);
  break;
case 'dependency-tree': {
  const visited={};
  m.default({filename:path.resolve(entry),directory:process.cwd(),visited});
  for(const [a,b] of Object.entries(visited)) add(a,Object.keys(b));
  break;
}
case 'esbuild':
  for(const [a,b] of Object.entries((await m.build({entryPoints:[entry],bundle:true,write:false,metafile:true})).metafile.inputs)) add(a,b.imports.map(i=>i.path));
  break;
case '@vercel/nft': {
  const {reasons}=await m.nodeFileTrace([entry],{base:process.cwd()});
  for(const [a,b] of reasons){add(a,[]);for(const p of b.parents)add(p,[a]);}
  break;
}
case 'typescript': {
  const ts=m.default, program=ts.createProgram([entry],{allowJs:true,noLib:true,types:[],module:ts.ModuleKind.ESNext});
  for(const f of program.getSourceFiles()) add(f.fileName,f.imports.map(i=>program.getResolvedModuleFromModuleSpecifier(i,f)?.resolvedModule?.resolvedFileName));
  break;
}
case 'ts-morph': {
  const project=new m.Project({compilerOptions:{allowJs:true,noLib:true,types:[]}});
  project.addSourceFileAtPath(entry); project.resolveSourceFileDependencies();
  for(const f of project.getSourceFiles())add(f.getFilePath(),f.getImportDeclarations().map(i=>i.getModuleSpecifierSourceFile()?.getFilePath()));
  break;
}
default: throw Error(name);
}
console.log(JSON.stringify({files:[...files],edges:[...edges]}));
