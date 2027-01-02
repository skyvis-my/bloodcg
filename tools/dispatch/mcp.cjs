#!/usr/bin/env node
const {McpServer}=require('@modelcontextprotocol/sdk/server/mcp.js');
const {StdioServerTransport}=require('@modelcontextprotocol/sdk/server/stdio.js');
const {z}=require('zod');
const path=require('node:path');
const {indexFiles,analyze}=require('./dispatch.cjs');
const index=process.argv[2];
if(!index)throw Error('Usage: node mcp.cjs INDEX');
const server=new McpServer({name:'bloodcg-dispatch',version:'1.0.0'});
server.registerTool('dispatch',{
  description:'Possible JS/TS targets at a UTF-8 byte offset in an indexed source file. Results are speculative.',
  inputSchema:{file:z.string().min(1),offset:z.number().int().nonnegative()},
  annotations:{readOnlyHint:true}
},({file,offset})=>{
  const files=indexFiles(index),id=files.indexOf(path.resolve(file));
  if(id<0)throw Error('Not indexed');
  const rows=[];
  analyze(files,[{file:id,offsets:[offset]}],row=>rows.push(row));
  return {content:[{type:'text',text:JSON.stringify(rows)}]};
});
server.connect(new StdioServerTransport()).catch(err=>{console.error(err);process.exitCode=1;});
