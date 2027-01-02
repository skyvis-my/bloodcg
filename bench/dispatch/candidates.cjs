const fs=require('fs'),path=require('path');
const {analyze,indexFiles}=require('../../tools/dispatch/dispatch.cjs');
const base=process.argv[2],name=process.argv[3];
const files=indexFiles(path.join(base,name+'.bin'));
const sample=JSON.parse(fs.readFileSync(path.join(base,name+'.dispatch.json'))).rows;
const selected=new Map();
for(const [file,offset] of sample){
  if(!selected.has(file))selected.set(file,[]);
  selected.get(file).push(offset);
}
const rows=new Map(),start=performance.now();
analyze(files,[...selected].map(([file,offsets])=>({file,offsets})),r=>rows.set(r.file+':'+r.offset,r));
const report={elapsed_ms:Math.round(performance.now()-start),sample:rows.size,typed:0,body:0,bodyHit:0,
  contractOnly:0,contractHit:0,truncated:0,possibleCount:0,withPossible:0,misses:[]};
for(const [src,offset,prop,key,line,targets] of sample){
  if(!targets.length)continue;
  const r=rows.get(src+':'+offset);
  if(!r)throw Error('Missing site '+src+':'+offset);
  report.typed++;
  report.truncated+=Number(r.truncated);
  report.possibleCount+=r.possible.length;
  report.withPossible+=Number(r.possible.length>0);
  const body=targets.some(t=>t[2]);
  const matches=(body?r.possible:r.contracts).some(p=>targets.some(([f,l,b])=>b===body&&p.file===f&&p.line===l));
  report[body?'body':'contractOnly']++;
  if(matches)report[body?'bodyHit':'contractHit']++;
  else if(report.misses.length<5)report.misses.push([src,line,key]);
}
console.log(name,report);
fs.writeFileSync(path.join(__dirname,name+'.json'),JSON.stringify(report,null,2)+'\n');
