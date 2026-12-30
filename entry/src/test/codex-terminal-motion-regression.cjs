const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = file => fs.readFileSync(path.join(__dirname, '../main/ets', file + '.ets'), 'utf8');
const row = read('component/CodexExecutionRow');
const page = read('pages/Index');
const timeline = read('model/CodexTimeline');
const scope = vm.createContext({exports:{}});
function run(src) {
  vm.runInContext(ts.transpileModule(src, {compilerOptions: {
    target:ts.ScriptTarget.ES2020, module:ts.ModuleKind.CommonJS
  }}).outputText, scope);
}
run(read('model/CodexTerminalMotion'));
Object.assign(scope,scope.exports);
const {paintCodexTerminal: paint, TERMINAL_PERIOD_MS: period} = scope;
function frame(ms) {
  const lines = [];
  const ctx = {
    globalAlpha:1, save(){}, restore(){}, clearRect(){}, arcTo(){}, closePath(){},
    beginPath(){this.path=[];}, moveTo(x,y){this.path.push([x,y]);}, lineTo(x,y){this.path.push([x,y]);},
    stroke(){lines.push({path:this.path, alpha:this.globalAlpha});},
    rect(x,y,w,h){this.bottom=y+h;}, clip(){}, translate(){}
  };
  paint(ctx, ms);
  return {lines,bottom:ctx.bottom};
}
const rest = frame(0);
assert.equal(rest.lines.length,3);
assert.deepEqual(frame(period),rest);
for (const t of [180,540]) {
  assert.deepEqual(frame(t).lines.slice(0,2),rest.lines.slice(0,2));
  assert.equal(frame(t).lines[2].alpha,0);
  assert.equal(frame(t+155).lines[2].alpha,1);
}
assert(frame(820).bottom > frame(900).bottom && frame(900).bottom > frame(980).bottom);
assert.equal(frame(900).bottom,8,'wipe clears cursor while top of prompt is still visible');
assert.deepEqual([1040,1160,1310,1510].map(t=>frame(t).lines.length),[1,2,3,4]);
assert(frame(1110).lines[1].path[1][0] < frame(1230).lines[1].path[1][0]);
assert(frame(1920).bottom > frame(2070).bottom);
assert.deepEqual(frame(period-1),rest);
for (let ms=0;ms<period;ms+=10) assert.deepEqual(frame(ms).lines[0],rest.lines[0]);

function method(src,signature) {
  const start=src.indexOf('  '+signature+'(');
  assert(start>=0,signature);
  return src.slice(start,src.indexOf('\n  }',start)+4);
}
run(timeline.slice(timeline.indexOf('export function isSettledCodexTurn'),timeline.indexOf('\n}',timeline.indexOf('export function isSettledCodexTurn'))+2) +
  '\nclass Harness {\n'+['private stopMotion','private syncMotion','aboutToDisappear'].map(s=>method(row,s)).join('\n')+
  method(page,'private isLiveTerminalActivity')+'\n} this.Harness=Harness;');
let starts=0, stops=0, frames=0;
scope.paintCodexTerminal=()=>{frames++;};
const h=Object.assign(new scope.Harness(),{ready:true,visible:false,foreground:true,
  getUIContext:()=>({createAnimator:()=>({play(){starts++;},finish(){stops++;this.onFrame(1);}})}),
  selectedCodexActiveTurnId:'current', canShowCodexTaskStatus:()=>true});
const cmd={turnId:'current',turnState:'active',activityKind:'command',activityStatus:'running'};
assert(h.isLiveTerminalActivity(cmd));
for (const change of [{activityKind:'image'},{turnId:'old'},{turnState:'interrupted'},
  {activityStatus:'completed'},{activityStatus:'pending'},{activityStatus:'failed'}]) {
  assert(!h.isLiveTerminalActivity({...cmd,...change}));
}
h.canShowCodexTaskStatus=()=>false;
assert(!h.isLiveTerminalActivity(cmd));
h.syncMotion();
assert.equal(starts,0);
h.visible=true;
h.syncMotion();
h.syncMotion();
assert.equal(starts,1);
const stale=h.motion.onFrame;
stale(.2);
h.foreground=false;
h.syncMotion();
h.foreground=true;
h.syncMotion();
stale(.5);
assert.equal(frames,1);
h.visible=false;
h.syncMotion();
h.visible=true;
h.syncMotion();
h.aboutToDisappear();
assert.deepEqual([starts,stops],[3,3]);
assert.match(page,/runningTerminal: this\.isLiveTerminalActivity\(message\)/);
assert.match(row,/this\.runningTerminal && !this\.summary/);
console.log('PASS: terminal blink, bottom-up erase, typing, active turn and motion lifecycle');
