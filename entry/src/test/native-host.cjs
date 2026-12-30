'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.join(__dirname, '../main');
const native = require(path.join(root, 'rust/target/release/starly_core.node'));

function install(context, ctor, observe) {
  const ctx = context || vm.createContext({});
  const modules = new Map();
  const calls = new Map();
  const errors = [];
  modules.set('libstarly_core.so', {create() {
    const call = native.create();
    return (op, s) => {
      calls.set(op, (calls.get(op) || 0)+1);
      if (observe) observe(op, s);
      try {return call(op,s);} catch (e) {errors.push(op); throw e;}
    };
  }});
  function load(id) {
    const mod = id.split('/').pop();
    if(modules.has(mod)) return modules.get(mod);
    const file = path.join(root,'ets',mod.startsWith('Codex')?'model':'service',mod+'.ets');
    const code = ts.transpileModule(fs.readFileSync(file,'utf8'), {compilerOptions:{
      target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS, experimentalDecorators:true
    }}).outputText;
    const exports = {};
    const log = {warn:msg=>{errors.push(msg);}};
    vm.runInContext('(function(exports,require,Observed,console){'+code+'\n})',ctx,{filename:file})(exports,load,t=>t,log);
    modules.set(mod,exports);
    return exports;
  }
  if (ctor) {
    const History = load('NativeHistory').NativeHistory;
    const instances = new WeakMap();
    Object.defineProperty(ctor.prototype,'transcriptKernel',{get() {
      if (!instances.has(this)) instances.set(this,new History(()=>[
        ...Array.from(this.pendingCodexSends?.keys()||[], k=>'local-'+k),
        ...(this.codexQueueItems||[]).filter(q=>q.threadId===this.selectedCodexTaskId).map(q=>'local-'+q.queueId)
      ]));
      return instances.get(this);
    }});
  }
  process.on('exit',()=>{assert.deepEqual(errors,[],'native call failed or used compatibility path');});
  return {load,calls};
}
module.exports = install;
