// Sample before asking TypeScript about receiver types. Do not run repository code.
const ts=require('typescript'), fs=require('fs'), crypto=require('crypto');
const [input,output]=process.argv.slice(2);
const files=JSON.parse(fs.readFileSync(input)), ids=new Map(files.map((p,i)=>[p,i]));
const roots=files.filter(p=>/\.[cm]?tsx?$/.test(p));
const program=ts.createProgram(roots,{noLib:true,types:[],allowJs:true,jsx:ts.JsxEmit.ReactJSX,
  module:ts.ModuleKind.ESNext,moduleResolution:ts.ModuleResolutionKind.Bundler});
const checker=program.getTypeChecker(), pool=[];
let member=0,computed=0;
for(const file of roots){
  const sf=program.getSourceFile(file), src=ids.get(file);
  function visit(n){
    if(ts.isCallExpression(n)){
      const e=n.expression;
      if(ts.isElementAccessExpression(e))computed++;
      if(ts.isPropertyAccessExpression(e)){
        member++;
        if((ts.isIdentifier(e.expression)||e.expression.kind===ts.SyntaxKind.ThisKeyword)&&ts.isIdentifier(e.name)&&!e.questionDotToken&&!n.questionDotToken){
          const pos=e.getStart(sf);
          const hash=crypto.createHash('sha256').update(src+'-'+pos).digest().readUInt32LE();
          pool.push({hash,src,pos,e});
        }
      }
    }
    ts.forEachChild(n,visit);
  }
  visit(sf);
}
pool.sort((a,b)=>a.hash-b.hash);
const rows=[];
for(const {src,pos,e} of pool.slice(0,1500)){
  const sf=e.getSourceFile(), name=e.name.text;
  const type=checker.getTypeAtLocation(e.expression);
  const targets=new Map();
  for(const t of type.isUnion()?type.types:[type]){
    const prop=checker.getPropertyOfType(t,name);
    for(const d of prop?.declarations||[]){
      const df=d.getSourceFile(), id=ids.get(df.fileName);
      if(id===undefined || !(ts.isMethodDeclaration(d)||ts.isMethodSignature(d)) ||
         d.modifiers?.some(m=>m.kind===ts.SyntaxKind.StaticKeyword))continue;
      const line=df.getLineAndCharacterOfPosition(d.name.getStart(df)).line+1;
      targets.set(id+':'+line,[id,line,!!d.body]);
    }
  }
  const offset=p=>Buffer.byteLength(sf.text.slice(0,p))+(fs.readFileSync(sf.fileName).subarray(0,3).toString('hex')==='efbbbf'?3:0);
  rows.push([src,offset(pos),offset(e.name.getStart(sf)),name,sf.getLineAndCharacterOfPosition(pos).line+1,[...targets.values()],e.expression.kind===ts.SyntaxKind.ThisKeyword]);
}
fs.writeFileSync(output,JSON.stringify({version:ts.version,member,computed,eligible:pool.length,rows}));
console.log(output,member,computed,pool.length,rows.filter(r=>r[5].length).length);
