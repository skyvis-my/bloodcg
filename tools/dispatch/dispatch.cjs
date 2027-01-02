#!/usr/bin/env node
// Read-only TypeScript enrichment. Possible edges never enter the confirmed CSR.
const ts = require('typescript');
const fs = require('node:fs');
const path = require('node:path');

function indexFiles(index) {
  const fd=fs.openSync(index,'r');
  try {
  const size=fs.fstatSync(fd).size;
  function read(at,length){
    if(at<0||at+length>size)throw Error('Invalid index range');
    const buf=Buffer.alloc(length);
    if(fs.readSync(fd,buf,0,length,at)!==length)throw Error('Short index read');
    return buf;
  }
  const data=read(0,48);
  if (data.readUInt32LE(0)!==1112491330 || ![2,3].includes(data.readUInt32LE(4)) ||
      data.readBigUInt64LE(32)!==BigInt(size)) throw Error('Invalid BloodCG index');
  const start = Number(data.readBigUInt64LE(40)), count = data.readUInt32LE(8);
  const table=read(start,count*40);
  return Array.from({length:count},(_,i)=>{
    const at=i*40, off=table.readUInt32LE(at), end=off+table.readUInt32LE(at+4);
    if (end>size) throw Error('Invalid file path');
    return path.resolve(read(off,end-off).toString('utf8'));
  });
  } finally {fs.closeSync(fd);}
}

const access = e => ts.isPropertyAccessExpression(e) || ts.isElementAccessExpression(e);
const strip = e => {
  while (ts.isParenthesizedExpression(e)||ts.isNonNullExpression(e)||ts.isAsExpression(e)) e=e.expression;
  return e;
};
function analyze(files, requests, emit, limit=32) {
  const roots=files.filter(p=>/\.[cm]?[jt]sx?$/.test(p));
  const program=ts.createProgram(roots,{noLib:true,types:[],allowJs:true,jsx:ts.JsxEmit.ReactJSX,
    module:ts.ModuleKind.ESNext,moduleResolution:ts.ModuleResolutionKind.Bundler});
  const checker=program.getTypeChecker(), ids=new Map(files.map((p,i)=>[p,i]));
  const classes=new Map(), children=new Map(), argumentsByName=new Map();
  const selected=new Map();
  for(const r of requests)selected.set(r.file,r.offsets && new Set(r.offsets));
  const symbol = n => {
    const s=checker.getSymbolAtLocation(n);
    return s && s.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(s) : s;
  };
  const push=(map,k,v)=>{if(!map.has(k))map.set(k,[]);map.get(k).push(v);};
  // Index explicit inheritance once. Structural checks below stay local and bounded.
  for(const file of roots){
    const sf=program.getSourceFile(file);
    if (!sf) throw Error('Missing source: '+file);
    for(const n of sf.statements){
      if(!ts.isClassDeclaration(n)&&!ts.isInterfaceDeclaration(n))continue;
      if(ts.isClassDeclaration(n))push(classes,sf,n);
      for(const h of n.heritageClauses||[])for(const base of h.types){
        for(const parent of symbol(base.expression)?.declarations||[])push(children,parent,n);
      }
    }
  }
  const importedCalls=new Map();
  // Resolve named imports only when following an exported callback.
  function importsFor(owner){
    if(!owner.modifiers?.some(m=>m.kind===ts.SyntaxKind.ExportKeyword))return [];
    if(!importedCalls.size){
      importedCalls.set(null,[]);
      for(const file of roots){
        const sf=program.getSourceFile(file);
        for(const stmt of sf.statements){
          if(!ts.isImportDeclaration(stmt))continue;
          const bindings=stmt.importClause?.namedBindings;
          if(!bindings||!ts.isNamedImports(bindings))continue;
          for(const spec of bindings.elements)
            push(importedCalls,(spec.propertyName||spec.name).text,[sf,spec.name.text]);
        }
      }
    }
    return importedCalls.get(owner.name.text)||[];
  }
  function argumentsFor(param){
    const owner=param.parent, sf=param.getSourceFile();
    if(!owner.name||!ts.isIdentifier(owner.name))return [];
    const slot=owner.parameters.indexOf(param);
    return [[sf,owner.name.text],...importsFor(owner)].flatMap(([sf,name])=>{
    if(!argumentsByName.has(sf)){
      const map=new Map();
      function walk(n){
        if(ts.isCallExpression(n)&&ts.isIdentifier(n.expression))push(map,n.expression.text,n);
        ts.forEachChild(n,walk);
      }
      walk(sf); argumentsByName.set(sf,map);
    }
    return (argumentsByName.get(sf).get(name)||[])
      .filter(n=>symbol(n.expression)?.declarations?.includes(owner))
      .map(n=>n.arguments[slot]).filter(Boolean);
    });
  }
  for(const [file,offsets] of selected){
    const sf=program.getSourceFile(files[file]);
    if(!sf)throw Error('File not in program: '+file);
    const bom=fs.readFileSync(sf.fileName).subarray(0,3).equals(Buffer.from([239,187,191]))?3:0;
    let last=0,bytes=bom;
    function walk(n){
      if(ts.isCallExpression(n)){
        const e=n.expression, start=e.getStart(sf);
        if(start>=last){bytes+=Buffer.byteLength(sf.text.slice(last,start));last=start;}
        const off=start===last?bytes:bom+Buffer.byteLength(sf.text.slice(0,start));
        if(!offsets||offsets.has(off))resolve(n,off);
      }
      ts.forEachChild(n,walk);
    }
    const writes=new Map();
    function collectWrites(n){
      if(ts.isBinaryExpression(n)&&n.operatorToken.kind===ts.SyntaxKind.EqualsToken&&ts.isIdentifier(n.left)){
        const sym=symbol(n.left);
        if(sym)push(writes,sym,n);
      }
      ts.forEachChild(n,collectWrites);
    }
    collectWrites(sf);
    function resolve(n,off){
      const targets=new Map(), declarations=new Map(), seen=new Set(), reasons=new Set();
      let truncated=false, unknown=false, dynamic=false, budget=256;
      function add(d){
        if(!d.name)return;
        const df=d.getSourceFile(), f=ids.get(df.fileName);
        if(f===undefined)return;
        const line=df.getLineAndCharacterOfPosition(d.name.getStart(df)).line+1;
        const name=d.name.getText(df), row={file:f,path:df.fileName,line,name};
        const map=d.body||d.initializer?targets:declarations;
        const key=f+':'+line+':'+name;
        if(map.size<limit||map.has(key))map.set(key,row);else truncated=true;
      }
      function visitType(t,key,expand=true){
        if(--budget<0){truncated=true;return;}
        if(t.isUnion()){for(const part of t.types)visitType(part,key,expand);return;}
        const p=checker.getPropertyOfType(t,key);
        for(const d of p?.declarations||[]){
          if(ts.isMethodDeclaration(d)||ts.isMethodSignature(d)||
             (ts.isPropertyDeclaration(d)&&d.initializer&&ts.isFunctionLike(d.initializer)))add(d);
        }
        if(!expand)return;
        const queue=[...(t.getSymbol()?.declarations||[])], visited=new Set();
        for(const owner of queue){
          if(visited.has(owner))continue;
          if(--budget<0){truncated=true;break;}
          visited.add(owner);
          if(ts.isInterfaceDeclaration(owner)){
            for(const cls of classes.get(owner.getSourceFile())||[]){
              if(--budget<0){truncated=true;break;}
              if(cls.name && checker.isTypeAssignableTo(checker.getTypeAtLocation(cls),t)){
                reasons.add('structural');queue.push(cls);
              }
            }
          }
          if(children.has(owner)){reasons.add('heritage');queue.push(...children.get(owner));}
          if(ts.isClassDeclaration(owner)&&owner.name)visitType(checker.getTypeAtLocation(owner),key,false);
        }
      }
      function follow(expr){
        if(--budget<0){truncated=true;return;}
        const e=strip(expr);
        if(seen.has(e))return;
        seen.add(e);
        if(ts.isCallExpression(e)&&ts.isPropertyAccessExpression(e.expression)&&e.expression.name.text==='bind'){
          reasons.add('bind');return follow(e.expression.expression);
        }
        if(access(e)){
          dynamic=true;
          if(ts.isPropertyAccessExpression(e)&&['call','apply'].includes(e.name.text)&&access(e.expression)){
            reasons.add(e.name.text);return follow(e.expression);
          }
          const receiver=e.expression, t=checker.getTypeAtLocation(receiver);
          reasons.add(receiver.kind===ts.SyntaxKind.ThisKeyword?'this':'receiver');
          const keys=new Set();
          if(ts.isPropertyAccessExpression(e))keys.add(e.name.text);
          else {
            reasons.add('computed');
            const k=e.argumentExpression, kt=checker.getTypeAtLocation(k);
            for(const part of kt.isUnion()?kt.types:[kt]){
              if(part.isStringLiteral()||part.isNumberLiteral())keys.add(String(part.value));
              else unknown=true;
            }
            if(ts.isIdentifier(k))for(const d of symbol(k)?.declarations||[]){
              if(ts.isParameter(d))for(const a of argumentsFor(d))if(ts.isStringLiteral(a))keys.add(a.text);
            }
          }
          for(const key of keys){
            const decl=ts.isIdentifier(receiver)?symbol(receiver)?.valueDeclaration:undefined;
            const init=decl&&ts.isVariableDeclaration(decl)&&decl.parent.flags&ts.NodeFlags.Const?decl.initializer:receiver;
            const exact=init&&ts.isNewExpression(init)&&symbol(init.expression)?.valueDeclaration;
            if(exact&&ts.isClassDeclaration(exact)&&t.getSymbol()?.valueDeclaration===exact){
              reasons.add('constructed');
              visitType(checker.getTypeAtLocation(init),key,false);
            }else visitType(t,key);
            // Without library declarations a for-of value can degrade to any.
            if(ts.isIdentifier(receiver))for(const d of symbol(receiver)?.declarations||[]){
              if(!ts.isVariableDeclaration(d))continue;
              const loop=d.parent.parent;
              if(ts.isForOfStatement(loop)&&ts.isArrayLiteralExpression(loop.expression)){
                reasons.add('iteration');
                for(const element of loop.expression.elements)visitType(checker.getTypeAtLocation(element),key);
              }
            }
          }
          return;
        }
        if(ts.isIdentifier(e)){
          for(const d of symbol(e)?.declarations||[]){
            if(ts.isParameter(d)){
              dynamic=true;unknown=true;reasons.add('callback');
              for(const arg of argumentsFor(d))follow(arg);
            } else if(ts.isVariableDeclaration(d)&&d.initializer){
              if(!(d.parent.flags & ts.NodeFlags.Const)){dynamic=true;unknown=true;reasons.add('mutable');
                // Only trust the last unconditional write in this block.
                const block=d.parent.parent.parent;
                const last=writes.get(symbol(e))?.filter(w=>w.end<=e.pos).at(-1);
                if(last&&ts.isExpressionStatement(last.parent)&&last.parent.parent===block&&
                   n.parent.parent===block)follow(last.right);
                continue;}
              if(ts.isFunctionLike(d.initializer))add(d);
              else {reasons.add('alias');follow(d.initializer);}
            } else if(ts.isFunctionDeclaration(d))add(d);
          }
        }
      }
      follow(n.expression);
      if(dynamic||offsets)emit({file,path:sf.fileName,offset:off,line:sf.getLineAndCharacterOfPosition(n.getStart(sf)).line+1,
        expression:n.expression.getText(sf).slice(0,160),optional:!!(n.questionDotToken||n.expression.questionDotToken),
        reasons:[...reasons],possible:[...targets.values()],contracts:[...declarations.values()],
        unknown:unknown||truncated||!targets.size,truncated});
    }
    walk(sf);
  }
}
module.exports={analyze,indexFiles};
if(require.main===module){
  if(process.argv[2]==='--flow-manifest'){
    if(process.argv.length!==4)throw Error('Usage: bloodcg-dispatch --flow-manifest REQUEST.json');
    const {files,requests}=JSON.parse(fs.readFileSync(process.argv[3],'utf8'));
    if(!Array.isArray(files)||!files.every(file=>typeof file==='string'&&path.isAbsolute(file))||
       !Array.isArray(requests)||!requests.every(request=>request&&Number.isSafeInteger(request.file)&&
         request.file>=0&&request.file<files.length&&(request.offsets===undefined||
           Array.isArray(request.offsets)&&request.offsets.every(offset=>Number.isSafeInteger(offset)&&offset>=0))))
      throw Error('Invalid flow manifest: expected absolute files and requests with valid file indexes and byte offsets');
    require('./flow.cjs').analyze(files,requests,row=>console.log(JSON.stringify(row)));
    return;
  }
  const flow=process.argv[2]==='--flow';
  const [index,...paths]=process.argv.slice(flow?3:2);
  if(!paths.length)throw Error('Usage: bloodcg-dispatch INDEX FILE [FILE ...]');
  const files=indexFiles(index);
  (flow?require('./flow.cjs').analyze:analyze)(files,paths.map(p=>{
    const file=files.indexOf(path.resolve(p));
    if(file<0)throw Error('Not indexed: '+p);
    return {file};
  }),row=>console.log(JSON.stringify(row)));
}
