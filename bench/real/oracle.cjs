// Run beside node_modules/typescript or set NODE_PATH to the locked peers install.
const ts=require('typescript'),fs=require('fs'),path=require('path');
const [input,output]=process.argv.slice(2);
const paths=JSON.parse(fs.readFileSync(input)), ids=new Map(paths.map((p,i)=>[p,i]));
const roots=paths.filter(p=>/\.[cm]?tsx?$/.test(p));
const opts={noLib:true,types:[],allowJs:true,jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.ESNext,moduleResolution:ts.ModuleResolutionKind.Bundler};
const prog=ts.createProgram(roots,opts), checker=prog.getTypeChecker();
const edges=[],calls=[];
let skipped=0;
for(const file of roots){
  const sf=prog.getSourceFile(file), src=ids.get(file);
  if(!sf)throw Error(file);
  const bom=fs.readFileSync(file).subarray(0,3).toString('hex')==='efbbbf'?3:0;
  for(const stmt of sf.statements){
    if(!(ts.isImportDeclaration(stmt)||ts.isExportDeclaration(stmt)))continue;
    const spec=stmt.moduleSpecifier;
    if(!spec||!/^\.\.?\//.test(spec.text))continue;
    const dest=prog.getResolvedModuleFromModuleSpecifier(spec,sf)?.resolvedModule?.resolvedFileName;
    if(!ids.has(dest)){skipped++;continue;}
    edges.push([src,ids.get(dest),spec.text,sf.getLineAndCharacterOfPosition(spec.getStart(sf)).line+1,
      ts.isExportDeclaration(stmt)?'reexport':!stmt.importClause?'sideEffect':stmt.importClause.isTypeOnly?'type':'import']);
  }
  function visit(n){
    if(ts.isCallExpression(n)&&ts.isIdentifier(n.expression)){
      const id=n.expression,s=checker.getSymbolAtLocation(id);
      const imp=s?.declarations?.find(ts.isImportSpecifier);
      if(imp && imp.parent.parent.parent.moduleSpecifier.text.startsWith('.')){
        const target=checker.getAliasedSymbol(s), d=target.valueDeclaration;
        if(d && (ts.isFunctionDeclaration(d)||(ts.isVariableDeclaration(d)&&d.initializer&&(ts.isArrowFunction(d.initializer)||ts.isFunctionExpression(d.initializer)))) && d.name && ts.isIdentifier(d.name)){
          const dest=ids.get(d.getSourceFile().fileName);
          if(dest!==undefined && src!==dest){
            const pos=id.getStart(sf);
            calls.push([src,bom+Buffer.byteLength(sf.text.slice(0,pos)),dest,d.name.text,
              sf.getLineAndCharacterOfPosition(pos).line+1,id.text,ts.isFunctionDeclaration(d)?'function':'variable',!!imp.propertyName]);
          }
        }
      }
    }
    ts.forEachChild(n,visit);
  }
  visit(sf);
}
fs.writeFileSync(output,JSON.stringify({ts:ts.version,files:roots.length,skipped,edges,calls}));
console.log(output,roots.length,edges.length,calls.length);
