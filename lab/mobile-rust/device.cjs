'use strict';
// Generate a temporary, isolated ArkVM test page using the exact production
// methods. Outputs source only. Does not modify the project or use a device.
const fs = require('node:fs');
const path = require('node:path');
const read = f => fs.readFileSync(path.join(__dirname,f),'utf8').replace(/\r/g,'');
const root = '../../entry/src/main/ets/';
const app = read(root+'pages/Index.ets');
const remote = read(root+'service/RemoteInputClient.ets');
function method(source,name) {
  const a = source.indexOf('  private '+name+'(');
  const b = source.indexOf('\n  }',a);
  if (a<0 || b<0) throw Error(name);
  return source.slice(a,b+4);
}
const names = ['cloneCodexMessage','codexMessageIndexById','equivalentCodexMessageIndex',
  'equivalentCodexMessage','resolveCodexMessageIdentity','deduplicateCodexMessages',
  'planOlderCodexMessages','insertCodexHistoryWindow','sameCodexMessage','matchPendingCodexMessage'];
const latest = method(app,'mergeLatestCodexMessages');
const from = latest.indexOf('    const nativePlan');
const to = latest.indexOf('    const restoreUnread');
if (from<0 || to < from) throw Error('latest boundary');
process.stdout.write(read('DeviceBench.ets.in')
  .replace('  // PRODUCTION_HISTORY_METHODS',()=>names.map(n=>method(app,n)).join('\n'))
  .replace('    // PRODUCTION_LATEST',()=>latest.slice(from,to).trimEnd())
  .replace('  // PRODUCTION_SEQUENCE',()=>method(remote,'acceptSyncStream').replace('private ','public ')));
