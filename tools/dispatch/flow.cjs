// Syntax only. Bindings, abstract values and dispatch are computed here.
const ts=require('typescript'),fs=require('node:fs'),path=require('node:path');
function union(...sets){
  const result=new Set();
  for(const values of sets){
    for(const value of values){
      result.add(value);
      if(result.size===64)return [...result];
    }
  }
  return [...result];
}
// Bound both small-file count and source text size. ASTs consume additional heap.
const parsedFileLimit=2048;
const parsedSourceLimit=22*1024*1024;
function analyze(files,requests,emit){
  const ids=new Map(files.map((p,i)=>[p,i])),modules=new Map(),sites=new Map();
  // Syntax and import names can be reused across independent flow stores.
  const parsed=new Map(),imports=new Map(),requestedPositions=new Map();
  let parsedSourceBytes=0;
  const wanted=new Map(requests.map(r=>[r.file,r.offsets&&new Set(r.offsets)]));
  const scope=parent=>({parent,locals:new Map()});
  let state=new Map(),steps=0,depth=0;
  const bind=(env,key,values)=>{
    const cell={};
    env.locals.set(key,cell);
    write(cell,values);
  };
  function lookup(env,key){
    for(;env;env=env.parent)if(env.locals.has(key))return env.locals.get(key);
  }
  function read(env,key){
    const values=state.get(lookup(env,key));
    if(!values)return [];
    if(values.length===1)return values[0].lazy?values[0].lazy():values;
    return values.some(v=>v.lazy)?values.flatMap(v=>v.lazy?v.lazy():[v]):values;
  }
  function prepare(nodes,env){
    for(const n of nodes){
      if(ts.isClassDeclaration(n)||ts.isFunctionDeclaration(n)){
        if(n.name)bind(env,n.name.text,[{node:n,env}]);
      }else if(ts.isVariableStatement(n)){
        for(const d of n.declarationList.declarations)if(ts.isIdentifier(d.name))bind(env,d.name.text,[]);
      }
    }
  }
  function load(id){
    if(modules.has(id))return modules.get(id);
    let cached=parsed.get(id);
    if(cached){
      parsed.delete(id);
      parsed.set(id,cached);
    }else{
      const raw=fs.readFileSync(files[id],'utf8'),bom=raw.startsWith('\uFEFF')?3:0;
      const sf=ts.createSourceFile(files[id],bom?raw.slice(1):raw,{
        languageVersion:ts.ScriptTarget.Latest,
        jsDocParsingMode:ts.JSDocParsingMode.ParseNone
      },true);
      const sourceBytes=raw.length*2;
      cached={sf,bom,sourceBytes};
      if(sourceBytes<=parsedSourceLimit){
        while(parsed.size>=parsedFileLimit||parsedSourceBytes+sourceBytes>parsedSourceLimit){
          const oldest=parsed.keys().next().value;
          parsedSourceBytes-=parsed.get(oldest).sourceBytes;
          parsed.delete(oldest);
        }
        parsed.set(id,cached);
        parsedSourceBytes+=sourceBytes;
      }
    }
    const {sf,bom}=cached;
    const env=scope(),exports=new Map();
    modules.set(id,{sf,env,exports,bom});
    prepare(sf.statements,env);
    if(!imports.has(id)){
      const links=[],names=[];
      for(const n of sf.statements){
        if(n.modifiers?.some(m=>m.kind===ts.SyntaxKind.ExportKeyword)&&n.name)
          names.push([n.modifiers.some(m=>m.kind===ts.SyntaxKind.DefaultKeyword)?'default':n.name.text,n.name.text]);
        if(!ts.isImportDeclaration(n)||!n.importClause||!n.moduleSpecifier.text?.startsWith('.'))continue;
        const base=path.resolve(path.dirname(files[id]),n.moduleSpecifier.text).replace(/\.js$/,'');
        const dep=['','.ts','.tsx','.js','.jsx','/index.ts','/index.js'].map(s=>ids.get(base+s)).find(i=>i!==undefined);
        if(dep===undefined)continue;
        const c=n.importClause;
        if(c.name)links.push([dep,c.name.text,'default']);
        if(c.namedBindings&&ts.isNamedImports(c.namedBindings))
          for(const s of c.namedBindings.elements)links.push([dep,s.name.text,(s.propertyName||s.name).text]);
      }
      imports.set(id,{links,names});
    }
    const {links,names}=imports.get(id);
    for(const [key,name] of names)exports.set(key,name);
    for(const [dep,local,key] of links){
      bind(env,local,[{lazy(){
        const m=load(dep);
        return m.exports.has(key)?read(m.env,m.exports.get(key)):[];
      }}]);
    }
    return modules.get(id);
  }
  function field(obj,key){
    if(!obj.fields.has(key))obj.fields.set(key,{});
    return obj.fields.get(key);
  }
  function member(obj,key){
    if(obj.node&&ts.isClassDeclaration(obj.node)){
      const method=obj.node.members.find(m=>ts.isMethodDeclaration(m)&&m.body&&m.name.getText()===key&&m.modifiers?.some(x=>x.kind===ts.SyntaxKind.StaticKeyword));
      return method?[{node:method,env:obj.env,self:obj}]:[];
    }
    if(!obj.fields)return [];
    const cell=field(obj,key);
    if(state.has(cell))return state.get(cell);
    const seen=new Set();
    for(let c=obj.cls;c&&!seen.has(c);){
      seen.add(c);
      const method=c.node.members?.find(m=>ts.isMethodDeclaration(m)&&m.body&&m.name.getText()===key&&!m.modifiers?.some(x=>x.kind===ts.SyntaxKind.StaticKeyword));
      if(method)return [{node:method,env:c.env,self:obj}];
      const base=c.node.heritageClauses?.find(h=>h.token===ts.SyntaxKind.ExtendsKeyword)?.types[0]?.expression;
      c=base&&ts.isIdentifier(base)?read(c.env,base.text)[0]:undefined;
    }
    return [];
  }
  function typed(t,env){
    if(!t)return [];
    if(ts.isUnionTypeNode(t))return t.types.flatMap(x=>typed(x,env));
    if(ts.isTypeReferenceNode(t))return read(env,t.typeName.getText()).filter(c=>c.node&&ts.isClassDeclaration(c.node)).map(cls=>({cls,fields:new Map()}));
    return [];
  }
  function report(n,values){
    const sf=n.getSourceFile(),file=ids.get(sf.fileName);
    if(!wanted.has(file))return;
    const pos=n.expression.getStart(sf);
    if(wanted.get(file)){
      if(!requestedPositions.has(file)){
        const bytes=Buffer.from(sf.text),bom=modules.get(file).bom;
        requestedPositions.set(file,new Set([...wanted.get(file)].map(off=>bytes.toString('utf8',0,off-bom).length)));
      }
      if(!requestedPositions.get(file).has(pos))return;
    }
    const offset=modules.get(file).bom+Buffer.byteLength(sf.text.slice(0,pos));
    if(wanted.get(file)&&!wanted.get(file).has(offset))return;
    const key=file+':'+offset;
    if(!sites.has(key))sites.set(key,{file,offset,line:sf.getLineAndCharacterOfPosition(pos).line+1,expression:n.expression.getText(),targets:new Map()});
    const row=sites.get(key);
    for(const {node:d} of values){
      if(!d?.body)continue;
      const src=d.getSourceFile(),f=ids.get(src.fileName),at=(d.name||d).getStart(src);
      row.targets.set(f+':'+at,{file:f,path:src.fileName,line:src.getLineAndCharacterOfPosition(at).line+1,name:d.name?.getText()||'<anonymous>'});
    }
  }
  function invoke(fn,args){
    const d=fn.node;
    if(!d?.body||depth>=6||steps>50000)return [];
    const env=scope(fn.env);
    if(fn.self)bind(env,'this',[fn.self]);
    d.parameters.forEach((p,i)=>bind(env,p.name.getText(),args[i]?.length?args[i]:typed(p.type,env)));
    depth++;
    const result=ts.isBlock(d.body)?block(d.body.statements,env):value(d.body,env);
    depth--;
    return result.length?result:typed(d.type,env);
  }
  // Journal only cells changed on this path. Nested joins write through
  // the enclosing journal so either arm starts with the same store.
  let journal;
  function write(cell,values){
    if(journal&&!journal.has(cell))journal.set(cell,state.get(cell));
    state.set(cell,values);
  }
  function fork(run){
    const parent=journal;
    journal=new Map();
    const result=run(),changes=new Map();
    for(const [cell,before] of journal){
      changes.set(cell,state.get(cell));
      if(before===undefined)state.delete(cell);
      else state.set(cell,before);
    }
    journal=parent;
    return {result,changes};
  }
  function branch(left,right){
    if(steps>50000)return [];
    const a=fork(left),b=fork(right);
    for(const cell of new Set([...a.changes.keys(),...b.changes.keys()])){
      const before=state.get(cell)||cell.original||[];
      write(cell,union(a.changes.get(cell)||before,b.changes.get(cell)||before));
    }
    return union(a.result,b.result);
  }
  function value(n,env){
    if(!n||++steps>50000)return [];
    const evalNode=x=>value(x,env);
    if(ts.isIdentifier(n))return read(env,n.text);
    if(n.kind===ts.SyntaxKind.ThisKeyword)return read(env,'this');
    if(ts.isStringLiteralLike(n)||ts.isNumericLiteral(n))return [{key:n.text}];
    if(ts.isArrowFunction(n)||ts.isFunctionExpression(n))return [{node:n,env}];
    if(ts.isParenthesizedExpression(n)||ts.isAsExpression(n)||ts.isNonNullExpression(n)||ts.isAwaitExpression(n))return evalNode(n.expression);
    if(ts.isConditionalExpression(n))return branch(()=>evalNode(n.whenTrue),()=>evalNode(n.whenFalse));
    if(ts.isArrayLiteralExpression(n))return n.elements.flatMap(evalNode);
    if(ts.isNewExpression(n)){
      if(depth>=6)return [];
      const args=(n.arguments||[]).map(evalNode);
      return evalNode(n.expression).filter(c=>c.node&&ts.isClassDeclaration(c.node)).map(cls=>{
        const obj={cls,fields:new Map()};
        depth++;
        for(const m of cls.node.members){
          if(ts.isPropertyDeclaration(m)&&m.initializer)write(field(obj,m.name.getText()),value(m.initializer,cls.env));
          if(ts.isConstructorDeclaration(m))invoke({node:m,env:cls.env,self:obj},args);
        }
        depth--;
        return obj;
      });
    }
    if(ts.isObjectLiteralExpression(n)){
      const obj={fields:new Map()};
      for(const p of n.properties)if(p.name)write(field(obj,p.name.getText()),ts.isMethodDeclaration(p)?[{node:p,env,self:obj}]:evalNode(p.initializer));
      return [obj];
    }
    if(ts.isPropertyAccessExpression(n)||ts.isElementAccessExpression(n)){
      const keys=n.name?[n.name.text]:evalNode(n.argumentExpression).map(v=>v.key);
      return evalNode(n.expression).flatMap(obj=>keys.flatMap(k=>member(obj,k)));
    }
    if(ts.isBinaryExpression(n)&&n.operatorToken.kind===ts.SyntaxKind.EqualsToken){
      const values=evalNode(n.right),lhs=n.left;
      if(ts.isIdentifier(lhs)){
        const cell=lookup(env,lhs.text);
        if(cell)write(cell,values);
      }else if(ts.isPropertyAccessExpression(lhs)){
        const objects=evalNode(lhs.expression).filter(o=>o.fields);
        for(const obj of objects){
          const key=lhs.name.text,cell=field(obj,key);
          if(!state.has(cell))cell.original=member(obj,key);
          write(cell,objects.length===1?values:union(member(obj,key),values));
        }
      }
      return values;
    }
    if(ts.isCallExpression(n)){
      const e=n.expression,helper=ts.isPropertyAccessExpression(e)&&['bind','apply','call'].includes(e.name.text);
      const funcs=evalNode(helper?e.expression:e),args=n.arguments.map(evalNode);
      if(helper&&e.name.text==='bind')return funcs.map(f=>({...f,self:args[0]?.[0]||f.self}));
      report(n,funcs);
      if(!funcs.length)for(const arg of args)for(const fn of arg)if(fn.node&&(ts.isArrowFunction(fn.node)||ts.isFunctionExpression(fn.node)))invoke(fn,[]);
      return funcs.slice(0,32).flatMap(fn=>invoke(fn,helper?args.slice(1):args));
    }
    ts.forEachChild(n,x=>{evalNode(x);});
    return [];
  }
  function statement(n,env){
    if(!n||steps>50000)return [];
    if(ts.isBlock(n))return block(n.statements,scope(env));
    if(ts.isIfStatement(n)){
      value(n.expression,env);
      return branch(()=>statement(n.thenStatement,env),()=>statement(n.elseStatement,env));
    }
    if(ts.isForStatement(n)||ts.isWhileStatement(n)){
      const loop=scope(env);
      if(n.initializer&&ts.isVariableDeclarationList(n.initializer)){
        for(const d of n.initializer.declarations)bind(loop,d.name.getText(),value(d.initializer,loop));
      }else value(n.initializer,loop);
      value(n.condition||n.expression,loop);
      return branch(()=>statement(n.statement,loop),()=>[]);
    }
    if(ts.isForOfStatement(n)&&ts.isVariableDeclarationList(n.initializer)){
      const loop=scope(env);
      bind(loop,n.initializer.declarations[0].name.getText(),value(n.expression,env));
      return statement(n.statement,loop);
    }
    if(ts.isVariableStatement(n)){
      for(const d of n.declarationList.declarations){
        const values=value(d.initializer,env);
        if(ts.isIdentifier(d.name))write(lookup(env,d.name.text),values.length?values:typed(d.type,env));
      }
    }else if(ts.isReturnStatement(n))return value(n.expression,env);
    else if(ts.isExpressionStatement(n))value(n.expression,env);
    return [];
  }
  function block(nodes,env){
    prepare(nodes,env);
    const returns=[];
    for(const n of nodes){
      returns.push(...statement(n,env));
      if(ts.isReturnStatement(n)||steps>50000)break;
    }
    return union(returns);
  }
  for(const id of wanted.keys()){
    steps=0;
    modules.clear();
    state=new Map();
    const {sf,env}=load(id);
    for(const n of sf.statements)statement(n,env);
    const offsets=wanted.get(id);
    const bytes=offsets&&Buffer.from(sf.text);
    const positions=offsets&&[...offsets].map(off=>bytes.toString('utf8',0,off-modules.get(id).bom).length);
    for(const n of sf.statements){
      if(!ts.isFunctionDeclaration(n)&&!ts.isClassDeclaration(n))continue;
      if(positions&&!positions.some(pos=>pos>=n.pos&&pos<n.end))continue;
      if(ts.isFunctionDeclaration(n)&&n.name)invoke({node:n,env},[]);
      if(ts.isClassDeclaration(n)){
        const self={cls:{node:n,env},fields:new Map()};
        for(const m of n.members){
          if(!ts.isMethodDeclaration(m))continue;
          if(positions&&!positions.some(pos=>pos>=m.pos&&pos<m.end))continue;
          invoke({node:m,env,self},[]);
        }
      }
    }
  }
  for(const {targets,...row} of sites.values())emit({...row,possible:[...targets.values()],unknown:true});
}
module.exports={analyze};
