const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const ets = path.join(__dirname, '../main/ets');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = file => fs.readFileSync(path.join(ets, file), 'utf8');
const compile = source => ts.transpileModule(source, {compilerOptions:{
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
}}).outputText;
const ctx = vm.createContext({exports:{}});
vm.runInContext(compile(read('model/CodexConnectionMotion.ets')),ctx);
Object.assign(ctx,ctx.exports);
const {codexConnectionMotion: motion, codexConnectionFrame: frame, CodexConnectionFrame,
  CODEX_CONNECTION_PILL_WIDTH: width, CODEX_CONNECTION_PILL_HEIGHT: height,
  CODEX_CONNECTION_GLYPH_SIZE: icon, CODEX_CONNECTION_LABEL_SIZE: font,
  CODEX_CONNECTION_PILL_PADDING: padding, CODEX_CONNECTION_LABEL_GAP: gap,
  CODEX_CONNECTION_CANVAS_INSET: inset, CODEX_CONNECTION_CANVAS_SIZE: canvasSize} = ctx.exports;
assert.deepEqual([width,height,icon,font,padding,gap,inset,canvasSize],[108,36,16,12,11,6,4,24]);
const names = ['局域网在线','公网在线','正在切换','电脑离线','中继未连接','未配对','连接超时','认证失败','连接中断'];
const specs = names.map(motion);
assert.equal(motion('公网未配对').kind, 'unpaired');
assert.match(motion('公网未配对').hint, /补齐公网配对/);
assert.deepEqual(specs.map(s=>s.kind),['lan','wan','switching','pc-off','relay-off','unpaired','timeout','auth','failed']);
assert.deepEqual(specs.map(s=>s.period),[2650,3800,1500,4250,4100,4900,4400,5000,4700]);
assert.deepEqual(specs.map(s=>s.phaseOffset),[400,650,140,720,840,1120,550,230,620]);
assert.deepEqual(specs.map(s=>s.symbol),['','','•','','','•','!','!','!']);
assert.equal(new Set(specs.map(s=>s.hint)).size,9);
for(const name of names) {
  assert(2 + 2*padding + icon + gap + name.length*font <= width,name+' fits the original header at standard text size');
}
const plain=f=>Object.fromEntries(Object.entries(f));
const still=plain(new CodexConnectionFrame());
const byKind = kind => specs.find(s=>s.kind===kind);
const near=(actual,want,why)=>assert(Math.abs(actual-want)<.001,why+': '+actual+' != '+want);
function at(kind,phase,expected) {
  const spec=byKind(kind);
  const progress=(phase+1-spec.phaseOffset/spec.period)%1;
  const actual=frame(spec,progress,true);
  for(const attribute of Object.keys(expected)) near(actual[attribute],expected[attribute],kind+' @ '+phase+' '+attribute);
}
at('lan',.00001,{scaleX:.60,alpha:.61});
at('lan',.67,{scaleX:2.33,alpha:0});
at('wan',.52,{rotation:161.2,alpha:.78});
at('switching',.25,{trailScale:1.30,trailAlpha:.30});
at('switching',.50,{x:3,scaleX:1.14});
at('pc-off',.50,{scaleX:1.75,alpha:.32});
at('relay-off',.48,{x:5,y:-3,rotation:-46,alpha:.51});
at('relay-off',.76,{x:4,y:-2,scaleX:.82,alpha:.06});
at('unpaired',.54,{scaleX:1.16,alpha:.59});
at('timeout',.51,{rotation:150,alpha:.70});
at('timeout',.77,{rotation:191,alpha:0});
at('auth',.05,{scaleX:1.18,scaleY:1.24});
at('auth',.16,{scaleX:1.18,scaleY:1.24});
at('auth',.40,{scaleX:1,scaleY:1});
at('failed',.17,{x:1,scaleX:1,alpha:.63});
at('failed',.59,{x:3,scaleX:1.16,alpha:0});
for(const spec of specs) {
  const frames=Array.from({length:32},(_,i)=>JSON.stringify(frame(spec,i/32,true)));
  assert(new Set(frames).size>1,spec.kind+' continues to move in a steady state');
  assert.deepEqual(plain(frame(spec,.35,false,frame(spec,.12,true))),still,'reduce motion clears the same reusable frame');
  const first=frame(spec,0,true), repeat=frame(spec,1,true);
  for(const key of Object.keys(first)) near(first[key],repeat[key],spec.kind+' continuous loop seam');
}

const native = read('component/CodexConnectionPill.ets');
const getMethod=(name,access='private ')=>{
  const start=native.indexOf('  '+access+name+'(');
  assert(start>=0,name);
  return native.slice(start,native.indexOf('\n  }',start)+4);
};
const methods=['onStatusChanged','canAnimate','redraw','syncMotion','stopMotion'].map(x=>getMethod(x))
  .concat(['aboutToAppear','aboutToDisappear'].map(x=>getMethod(x,'')));
vm.runInContext(compile('class Harness {'+methods.join('\n')+'} this.Harness=Harness;'),ctx);
const drivers=[], paints=[], listeners=new Set();
let starts=0, stops=0;
ctx.accessibility={
  isAnimationReduceEnabledSync:()=>false,
  onAnimationReduceStateChange:callback=>listeners.add(callback),
  offAnimationReduceStateChange:callback=>assert(listeners.delete(callback)),
};
const h=Object.assign(new ctx.Harness(),{label:names[0],spec:specs[5],ready:true,visible:false,foreground:true,
  mounted:false,reduced:false,motionAllowed:true,onReduceMotionChanged:()=>{},
  getUIContext:()=>({createAnimator(options){
    const a={options,play(){starts++},finish(){stops++;this.onFrame(1)}};
    drivers.push(a);return a;
  }}),
  draw(progress,isAnimated){paints.push([this.spec.kind,progress,isAnimated]);}
});
h.aboutToAppear(); assert.equal(listeners.size,1);
h.syncMotion(); assert.equal(starts,0);
h.visible=true; h.syncMotion(); h.syncMotion(); assert.equal(starts,1);
assert.equal(drivers[0].options.iterations,-1);
const stale=drivers[0].onFrame;
drivers[0].onFrame(.24);
assert.deepEqual(paints.at(-1),['lan',.24,true]);
h.label='电脑离线'; h.onStatusChanged();
assert.equal(stops,1); assert.equal(starts,2);
assert.deepEqual(paints.at(-1),['pc-off',0,true]);
assert.equal(drivers[1].options.duration,specs[3].period);
drivers[1].onFrame(.31); stale(.5);
assert.deepEqual(paints.at(-1),['pc-off',.31,true],'a stopped state cannot repaint a newer label');
h.motionAllowed=false; h.syncMotion();
assert.equal(stops,2);
assert.deepEqual(paints.at(-1),['pc-off',0,false],'covered home view stops');
h.motionAllowed=true; h.syncMotion();
h.foreground=false;h.syncMotion();
assert.equal(stops,3,'background pauses the driver');
h.foreground=true;h.reduced=true;h.syncMotion();assert.equal(starts,3);
h.reduced=false;h.syncMotion();assert.equal(starts,4);
h.aboutToDisappear();assert.equal(stops,4);assert.equal(listeners.size,0);
assert.equal(h.ready,false);assert.equal(h.driver,undefined);
assert.match(native,/Button\(\{ type: ButtonType.Normal, stateEffect: false \}\)/);
assert.match(native,/\.width\(CODEX_CONNECTION_PILL_WIDTH\)\.height\(CODEX_CONNECTION_PILL_HEIGHT\)/);
assert.match(native,/\.accessibilityText\(this\.actionLabel \+ '：' \+ this\.label\)/);
assert.match(native,/app\.media\.studio_lan_online/);
assert.match(native,/app\.media\.studio_wan_online/);

// Run the real native painter against a bounded canvas. Sample the partial
// arcs as well, since the start angles are what keep the two broken waves in.
const constants=native.slice(native.indexOf('const GLYPH_CENTER'),native.indexOf('@Component'));
vm.runInContext(compile(constants+'\nclass CanvasHarness {'+['arc','dash','draw'].map(x=>getMethod(x)).join('\n')+'} this.CanvasHarness=CanvasHarness;'),ctx);
let matrix=[1,0,0,1,0,0], stack=[], shapes=0;
const multiply=(a,b,c,d,e,f)=>{
  const [p,q,r,s,x,y]=matrix;
  matrix=[p*a+r*b,q*a+s*b,p*c+r*d,q*c+s*d,p*e+r*f+x,q*e+s*f+y];
};
const check=(x,y,margin=0)=>{
  const [a,b,c,d,e,f]=matrix;
  for(const n of [a*x+c*y+e,b*x+d*y+f]) assert(n-margin>=-.001&&n+margin<=canvasSize+.001,'animation mark stays in its reserved canvas');
};
const c={
  clearRect(x,y,w,h){assert.deepEqual([x,y,w,h],[0,0,canvasSize,canvasSize]);},
  save(){stack.push(matrix.slice());},
  restore(){matrix=stack.pop();},
  translate(x,y){multiply(1,0,0,1,x,y);},
  rotate(rad){multiply(Math.cos(rad),Math.sin(rad),-Math.sin(rad),Math.cos(rad),0,0);},
  scale(x,y){multiply(x,0,0,y,0,0);},
  beginPath(){},
  moveTo(x,y){check(x,y,.6);},lineTo(x,y){check(x,y,.6);},
  ellipse(x,y,rx,ry,rot,start,end){
    assert.equal(rot,0);
    for(let j=0;j<=20;j++){
      const a=start+(end-start)*j/20;
      check(x+rx*Math.cos(a),y+ry*Math.sin(a),Math.hypot(matrix[0],matrix[1])/2);
    }
  },
  stroke(){shapes++;},fill(){shapes++;},
  fillText(symbol,x,y){assert(['!','•'].includes(symbol));assert.equal(this.font,'normal 700 14vp sans-serif');check(x,y,4);shapes++;},
};
const art=Object.assign(new ctx.CanvasHarness(),{ctx:c,frame:new CodexConnectionFrame(),dark:false});
for(const spec of specs) {
  art.spec=spec;
  shapes=0;
  for(let i=0;i<=100;i++) art.draw(i/100,true);
  assert(shapes>0,spec.kind+' actually paints a motion or symbol');
  assert.equal(stack.length,0);
  assert.deepEqual(matrix,[1,0,0,1,0,0]);
  art.dark=true; shapes=0; art.draw(.25,false);
  assert.equal(shapes,spec.symbol.length?1:0,'reduce motion retains only the real status artwork');
  assert.equal(c.fillStyle,spec.darkInk);
  art.dark=false;
}
console.log('PASS: exact 108×36 prototype, nine matching loop periods and poses, stable canvas, route-safe visibility and reduced motion');
