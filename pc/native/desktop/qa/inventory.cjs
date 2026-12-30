// Independent protocol inventory for reviewers. No imports of the running application.
// Run with Node from any directory; only reads tracked reference sources.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const pc = path.resolve(__dirname, '../../..');
const read = p => fs.readFileSync(path.join(pc,p),'utf8');
const host = read('starly_bridge.py');
const client = read('../entry/src/main/ets/service/RemoteInputClient.ets');
const dsh = read('deepseek_harness.py');
const dshView = read('../entry/src/main/ets/component/DeepSeekWorkspace.ets');
const routes = {
  network: ['codex_webrtc_offer'],
  sync: ['codex_snapshot_request','codex_metrics_request','codex_thread_request',
    'codex_watch','codex_thread_read_cancel','codex_activity_detail_request'],
  engine: ['codex_send','codex_image_send','codex_queue_snapshot_request',
    'codex_queue_receipt_request','codex_queue_cancel','codex_queue_retry',
    'codex_queue_continue','codex_queue_edit','codex_queue_steer','codex_native_settings_get',
    'codex_native_settings_apply','codex_queued_settings_get','codex_queued_settings_apply',
    'codex_prediction_request','codex_question_seen','codex_user_input'],
  media: ['codex_image_release','codex_image_stage','codex_image_chunk','codex_file_stage',
    'codex_resource_request','codex_resource_read_cancel'],
  backend: ['codex_create','codex_archive','codex_rename','codex_interrupt','codex_goal_update',
    'codex_approval_decision','input','enter'],
  harness: ['dsh_list','dsh_follow','dsh_unfollow','dsh_page','dsh_send','dsh_check'],
  host: ['ping']
};
function literals(source) {
  return [...source.matchAll(/['"]((?:dsh_|codex_)[a-z_]+|ping|input|enter)['"]/g)].map(m=>m[1]);
}
const routeSet = new Set(Object.values(routes).flat());
assert.equal(routeSet.size, Object.values(routes).flat().length);
const dispatch = host.slice(host.indexOf('async def _handle_message('),host.indexOf('def _decode_request('));
const items = new Set();
for(const m of dispatch.matchAll(/message_type\s*(?:==\s*"([a-z_]+)"|in\s*\(([^)]*)\))/g)){
  if(m[1]) items.add(m[1]);
  if(m[2]) for(const name of literals(m[2])) items.add(name);
}
for(const p of [read('codex_native_settings.py').split('\n').filter(v=>/^(GET_SETTINGS|GET_QUEUED|APPLY_SETTINGS|APPLY_QUEUED) =/.test(v)).join('\n'),
  dsh.split('\n').find(v=>v.startsWith('REQUESTS ='))]) for(const name of literals(p)) items.add(name);
assert.deepEqual([...items].sort(),[...routeSet].sort(),'regenerate and audit the protocol inventory');
const mobile = new Set(literals(client+'\n'+dshView));
const tests = fs.readdirSync(pc).filter(f=>/^test_.*\.py$/.test(f));
const methods = tests.map(f=>(read(f).match(/^\s*(?:async )?def test_/gm) || []).length);
const summary={
  reference:{testFiles:tests.length,testMethods:methods.reduce((a,b)=>a+b,0)},
  operations:items.size,
  mobileLiterals:[...routeSet].filter(n=>mobile.has(n)).length,
  notLiteralOnTwoMobileFiles:[...routeSet].filter(n=>!mobile.has(n)),
  domains:Object.fromEntries(Object.entries(routes).map(([key,v])=>[key,v.length])),
};
function collect(dir) {
  if(!fs.existsSync(dir)) return '';
  return fs.readdirSync(dir,{withFileTypes:true}).map(e=>{
    const name=path.join(dir,e.name);
    if(e.isDirectory())return collect(name);
    if(e.isFile()&&name.endsWith('.rs')&&!e.name.startsWith('test')) {
      const source=fs.readFileSync(name,'utf8');
      return source.replace(/#\[cfg\(test\)\]\s*(?:pub\s*)?mod\s+\w+\s*\{[\s\S]*$/, '')
        .replace(/^\s*\/\/.*$/gm,'');
    }
    return '';
  }).join('\n');
}
// Presence is only a review aid. It is NOT evidence that the operation works.
// --release rejects missing literals and references to the old interpreter.
if(process.argv.includes('--progress')||process.argv.includes('--release')){
  const dirs=fs.readdirSync(path.resolve(__dirname,'..'),{withFileTypes:true}).filter(e=>e.isDirectory()&&e.name!=='qa');
  const sources=dirs.map(e=>collect(path.resolve(__dirname,'..',e.name,'src'))).join('\n');
  const found = new Set(literals(sources));
  summary.missingInRust=[...routeSet].filter(n=>!found.has(n));
  summary.sourceBytes=Buffer.byteLength(sources);
  summary.requiresReview=(sources.match(/.*(?:python(?:\d+(?:\.\d+)?)?(?:\.exe|\.dll)|(?:starly_bridge|deepseek_harness|codex_client|codex_queue)\.py|pyo3::).*/ig)||[]).length;
  if(process.argv.includes('--release')&&(summary.missingInRust.length||summary.requiresReview)){
    process.exitCode=1;
  }
}
if(require.main===module) console.log(JSON.stringify(summary,null,2));
module.exports={routes};
