const path=require('node:path'),fs=require('node:fs'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../../tools/dispatch');
const dep=require('node:module').createRequire(path.join(root,'package.json'));
const {Client}=dep('@modelcontextprotocol/sdk/client/index.js');
const {StdioClientTransport}=dep('@modelcontextprotocol/sdk/client/stdio.js');
const cwd=fs.realpathSync(fs.mkdtempSync(path.join(require('node:os').tmpdir(),'dispatch-')));
const client=new Client({name:'test',version:'1'});
async function run(){
  const file=path.join(cwd,'lib.ts');
  const src='export function invoke(cb:()=>void){cb()}\nfunction local(){let f=first; f=second; f();}\nfunction first(){}\nfunction second(){}';
  fs.writeFileSync(file,src);
  fs.writeFileSync(path.join(cwd,'use.ts'),"import {invoke as call} from './lib'; function actual(){} call(actual);");
  require('node:child_process').execFileSync(path.resolve(process.argv[2]),['index','.'],{cwd});
  await client.connect(new StdioClientTransport({command:process.execPath,args:[path.join(root,'mcp.cjs'),'.bloodcg/index.bin'],cwd}));
  for(const [expr,name] of [['cb()','actual'],['f()','second']]){
    const result=await client.callTool({name:'dispatch',arguments:{file,offset:src.indexOf(expr)}});
    assert.deepEqual(JSON.parse(result.content[0].text)[0].possible.map(p=>p.name),[name]);
  }
}
run().finally(async()=>{await client.close();fs.rmSync(cwd,{recursive:true,force:true});});
