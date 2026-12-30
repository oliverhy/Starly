'use strict';
const {spawnSync}=require('node:child_process');
const fs=require('node:fs');
const path=require('node:path');
const os=require('node:os');
const crypto=require('node:crypto');
const assert=require('node:assert/strict');
const dir=path.join(__dirname,'target');
const exe=path.join(dir,'release','starly_mobile_lab'+(process.platform==='win32'?'.exe':''));
function invoke(cmd,args){
  const r=spawnSync(cmd,args,{cwd:__dirname,encoding:'utf8',windowsHide:true,maxBuffer:128*1024*1024});
  if(r.status!==0) throw Error(r.stderr || r.error || cmd);
  return r.stdout;
}
function worker(rt,mode,file) {
  if(rt==='control') file=path.join(dir,'control-'+path.basename(file));
  return JSON.parse(rt!=='ark'?invoke(exe,[mode,file]):
    invoke(process.execPath,['worker.cjs',mode,file]));
}
function firstDiff(a,b,key='root') {
  if(a===b)return;
  if(a&&b&&typeof a==='object'&&typeof b==='object'){
    for(const k of new Set([...Object.keys(a),...Object.keys(b)])){
      const res=firstDiff(a[k],b[k],key+'.'+k);
      if(res)return res;
    }
  } else return key+' ark='+String(a).slice(0,100)+' rust='+String(b).slice(0,100);
}
const baseline=require('./baseline.cjs').prepare();
const {tests,edges}=require('./fixtures.cjs')();
const report={baseline,host:{platform:process.platform,arch:process.arch,cpu:os.cpus()[0].model,
  node:process.version,rustc:invoke('rustc',['-V']).trim()},cases:{}};
const files={};
for(const [name,c] of Object.entries({...edges,...tests})){
  const file=path.join(dir,name+'.json');
  const raw=JSON.stringify(c);
  fs.writeFileSync(file,raw);
  files[name]=file;
  const a=worker('ark','verify',file),b=worker('rust','verify',file);
  const diff=firstDiff(a,b);
  if(diff)throw Error(name+' '+diff);
  assert.deepStrictEqual(a,b);
  if(c.kind==='markdown'){
    fs.writeFileSync(path.join(dir,'control-'+name+'.json'),JSON.stringify({...c,kind:'markdown-control'}));
    assert.deepStrictEqual(a,worker('control','verify',file));
  }
  console.log('PASS',name);
  report.cases[name]={sha256:crypto.createHash('sha256').update(raw).digest('hex'),
    work:c.wire?Buffer.byteLength(c.wire):c.prior? [c.prior.length,c.page.length]:(c.texts||c.frames).length,
    units:{parse:'UTF-8 bytes',merge:'prior + page rows',markdown:'renders',stream:'packets'}[c.kind],
    verified:true};
}
if(process.argv.includes('--verify')) process.exit(0);

function summarize(runs){
  const samples=runs.flatMap(r=>r.samples).sort((a,b)=>a-b);
  const n=runs.reduce((s,v)=>s+v.samples.length*v.batch,0);
  const cpu=runs.reduce((s,v)=>s+v.cpuMs,0)/n;
  const percentile=q=>samples[Math.ceil(q*samples.length)-1];
  const peak=Math.max(...runs.map(v=>v.peakRss))/1048576;
  return {median:percentile(.5),p95:percentile(.95),cpu,peak,n,runs};
}
const names=Object.keys(tests);
const rounds=4;
for(const name of names){
  const rt=tests[name].kind==='markdown'?['ark','rust','control']:['ark','rust'];
  const results={ark:[],rust:[],control:[]};
  for(let i=0;i<rounds;i++){
    for(const engine of (i%2?[...rt].reverse():rt)){
      results[engine].push(worker(engine,'bench',files[name]));
    }
  }
  const ark=summarize(results.ark),rust=summarize(results.rust);
  const speed=ark.median/rust.median;
  report.cases[name].results={ark,rust,speed};
  if(results.control.length) report.cases[name].results.control=summarize(results.control);
  console.log(name,...[ark.median,rust.median,speed].map(v=>v.toFixed(4)));
}
report.rounds=rounds;
fs.writeFileSync(path.join(__dirname,'results.json'),JSON.stringify(report,null,2)
  .replace(/"samples": \[[^\]]+\]/g, s=>s.replace(/\s+/g,''))+'\n');
