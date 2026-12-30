// Execute the page handlers against a fake viewport. No device, settings or network.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = relative => fs.readFileSync(path.join(__dirname, '../main/ets', relative), 'utf8');
const page = read('pages/Index.ets');
const view = read('component/CodexMarkdownView.ets');
const method = (name, source = page) => {
  const start = source.search(new RegExp('^  (?:private )?' + name + '\\(', 'm'));
  const end = source.indexOf('\n  }', start);
  assert(start >= 0 && end > start, name);
  return source.slice(start, end + 4);
};
const ctx = vm.createContext({
  exports: {}, TouchType: { Down:0, Move:1, Up:2, Cancel:3 }, SourceType: { Mouse:1, TouchScreen:2 },
  codexReadingTiming: hiding => ({ hiding }), codexTimelineIndexOf: (rows,id) => rows.findIndex(r=>r.items[0].id===id)
});
const run = source => vm.runInContext(ts.transpileModule(source, {compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
}}).outputText, ctx);
run(read('model/CodexHistoryMotion.ets'));
Object.assign(ctx,ctx.exports);
const names = ['handleCodexReadingTap','setCodexImmersion','resetCodexImmersion','restoreCodexReadingPosition',
  'handleCodexHistoryTouch','resetCodexHistoryPull','visibleCodexReadingId','codexHistoryAnchorY',
  'isCodexHistoryAtStart','onBackPress','handleCodexConversationDismiss','addCodexQuestion','addCodexApproval'];
run('class Page {\n' + names.map(name => method(name)).join('\n') + '\n}; this.Page=Page');
const ui = [], moves = [];
let y = -28, offset = 240, hides = 0;
const h = Object.assign(new ctx.Page(), {
  selectedCodexTaskId:'t', codexImmersive:false, isCodexConversationOpen:true,
  codexChatPinnedToBottom:false, codexChatUserBrowsing:true, codexFirstVisibleSlot:0,
  codexDisplayedRows:[{kind:'message',items:[{id:'m1'}]}], codexCommand:'未发送的草稿',
  codexFocusReading:true, codexFocusExpandedTurnItemIds:['cmd'], keyboardInset:0,
  codexChatViewerKind:'', approvalId:'', codexTaskMenuId:'', codexSettingsMenu:'',
  getUIContext:()=>({animateTo(opts,fn){ui.push(opts.hiding); fn();}}),
  codexChatScroller:{getItemRect:()=>({y,height:154}),currentOffset:()=>({yOffset:offset}),
    scrollBy(_x,delta){moves.push(delta);y-=delta;}},
  performCodexChatBottomScroll(smooth){assert.equal(smooth,false); moves.push('end');},
  pauseCodexChatFollowing(){this.codexChatUserBrowsing=true; this.codexChatPinnedToBottom=false;},
  canPullOlderCodexHistory:()=>false, armCodexCommandArchive(){}, dismissKeyboardForBack(){
    if(!this.keyboardInset) return false;
    hides++; this.keyboardInset=0; return true;
  }
});
const touch = (type,x=12,y=200) => {
  const p = {id:1,windowX:x,windowY:y};
  h.handleCodexHistoryTouch({type,touches:type===2?[]:[p],changedTouches:[p]});
};
const click = () => h.handleCodexReadingTap({source:2});
const tap = () => { touch(0); touch(2); click(); };
const resize = (a,b) => {
  assert(h.codexReadingResizePending);
  h.restoreCodexReadingPosition({globalPosition:{y:a}},{globalPosition:{y:b}});
  assert(!h.codexReadingResizePending);
};

// Toggling once per physical tap keeps a partly visible message at the
// same screen coordinate, including when the native list also compensates.
tap();
click();
assert.deepEqual(ui,[true]);
resize(97,38);
assert.equal(y+38,97-28);
tap();
resize(38,97);
assert.deepEqual(moves,[-59,59]);
assert(!h.codexImmersive);
assert.equal(h.codexCommand,'未发送的草稿');
assert(h.codexFocusReading);
assert.deepEqual(h.codexFocusExpandedTurnItemIds,['cmd']);
tap();
y+=59;
resize(97,38);
assert.equal(moves.length,2);
h.resetCodexImmersion();

// A drag that returns to its start, a long press, a cancel, and the
// dismissal of a popup or keyboard must not enter immersive reading.
touch(0); touch(1,30); touch(2); click();
touch(0); h.codexReadingDownAt -= 450; touch(2); click();
touch(0); touch(3); click();
h.codexStatusDetailsVisible=true;
touch(0); h.codexStatusDetailsVisible=false; touch(2); click();
h.keyboardInset=240;
tap();
assert.equal(hides,1);
assert.deepEqual(ui,[true,false,true]);

// Following the live tail survives the Down event and hardware Back
// restores the composer before navigating out of this task.
h.codexChatPinnedToBottom=true;
h.codexChatUserBrowsing=false;
tap(); resize(97,38);
assert(h.codexImmersive && h.codexChatPinnedToBottom && !h.codexChatUserBrowsing);
ctx.DismissReason = { PRESS_BACK:0 };
h.handleCodexConversationDismiss({reason:0, dismiss:()=>assert.fail('unexpected task dismissal')});
resize(38,97);
assert(!h.codexImmersive && h.isCodexConversationOpen);
assert.deepEqual(moves,[-59,59,'end','end']);

// Short conversation: do not create a gap above the first message.
offset=0;
h.codexChatUserBrowsing=true;
h.codexChatPinnedToBottom=false;
tap(); resize(97,38);
assert.equal(moves.length,4);
h.resetCodexImmersion();
assert(!h.codexImmersive);

// Run the real mixed rich-text callbacks, including a missing target.
const spans = [];
const chain = {onClick:fn=>spans.push(fn)};
for (const k of ['fontWeight','fontStyle','fontFamily','fontColor','decoration']) chain[k]=()=>chain;
Object.assign(ctx,{ForEach:(items,cb)=>items.forEach(cb), Span:()=>chain,
  FontStyle:{}, FontWeight:{}, TextDecorationType:{}});
run('class Markdown {\n'+method('inlineSpans',view)+'\n}; this.Markdown=Markdown');
const opened = [];
const md = Object.assign(new ctx.Markdown(),{resources:['file'],canPreviewOriginal:()=>true,
  onOpenResource:resource=>opened.push(resource), onBodyTap:click});
md.inlineSpans([{kind:'bold',resourceIndex:-1},{kind:'link',resourceIndex:0},{kind:'link',resourceIndex:-1}]);
for (const i of [1,2,0]) {
  touch(0); touch(2); spans[i]({source:2});
  assert.equal(h.codexImmersive,i===0);
}
assert.deepEqual(opened,['file']);
resize(97,38);

// New requests in the current conversation reveal the controls; events
// from other threads and replayed questions do not interrupt reading.
ctx.CodexQuestionCardState = class { open(){ return true; } };
Object.assign(h,{codexQuestionCards:[], focusRequestedCodexQuestion(){}, isInlineCodexQuestion:()=>false,
  approvalQueue:[], dismissedApprovalIds:new Set(), showNextApproval(){}});
const question = {id:'q',threadId:'t',questions:[]};
h.addCodexQuestion({...question,id:'other',threadId:'other'},false);
assert(h.codexImmersive);
h.addCodexQuestion(question,false);
assert(!h.codexImmersive);
resize(38,97);
tap(); resize(97,38);
h.addCodexQuestion(question,false);
assert(h.codexImmersive);
h.addCodexApproval({id:'a',threadId:'t',method:'approve'},false);
assert(!h.codexImmersive);
assert.equal(h.codexCommand,'未发送的草稿');
const surface = method('buildCodexConversationSurface');
assert.match(surface,/if \(!this.codexImmersive\)\s*\{\s*this.buildCodexConversationHeader\(showBack\)\s*\}/);
assert.match(surface,/LazyForEach[\s\S]*?handleCodexReadingTap\(event\)[\s\S]*?if \(!this.codexImmersive\)[\s\S]*?codexReadingBarTransition\(false\)/);
assert.match(surface,/restoreCodexReadingPosition\(/);
console.log('PASS: immersive reading anchors, follow, back, gestures, keyboard, rich text, questions and approvals');

// The viewport should lose both fixed margins. Only the first/last item
// retains spacing, so scrolling in the middle uses the whole screen.
assert.match(method('buildCodexConversationCover'),/top: this\.codexImmersive \? 0 : 38, bottom: this\.keyboardInset/);
assert.match(surface,/top: this\.codexImmersive \? 0 : 14, bottom: this\.codexImmersive \? 0 : 18/);
assert.match(surface,/\.contentStartOffset\(this\.codexImmersive \? 14 : 0\)/);
assert.match(surface,/\.contentEndOffset\(this\.codexImmersive \? 18 : 0\)/);
assert.match(page,/@Watch\('syncCodexReadingBars'\) private codexImmersive/);
assert.match(method('aboutToDisappear'),/this\.codexReadingBars\.showContentOnly\(\)/);

async function checkSystemBars() {
  const calls = [];
  let release;
  const owner = {
    getWindowStatus:()=>1,
    getWindowProperties:()=>({isFullScreen:false}),
    getWindowAvoidArea:type=>({topRect:{height:122},bottomRect:{height:type===4?87:0}}),
    setSpecificSystemBarEnabled:async (name,visible) => {
      calls.push([name,visible]);
      if (name==='status' && !visible) await new Promise(resolve=>{ release=resolve; });
    }
  };
  const arkWindow = {
    findWindow:name=>{ assert.equal(name,'starly');return owner; },
    WindowStatusType:{FULL_SCREEN:1},AvoidAreaType:{TYPE_SYSTEM:0,TYPE_NAVIGATION_INDICATOR:4}
  };
  ctx.require=id=>{assert.equal(id,'@kit.ArkUI');return {window:arkWindow};};
  run(read('service/CodexReadingBars.ets'));
  const bars=new ctx.exports.CodexReadingBars();
  const hiding=bars.showContentOnly('starly');
  await Promise.resolve();
  assert.deepEqual(calls,[['status',false],['navigationIndicator',false]]);
  const restoring=bars.showContentOnly();
  release();
  await Promise.all([hiding,restoring]);
  assert.deepEqual(calls.slice(2),[['status',true],['navigationIndicator',true]]);
  calls.length=0;
  // Preserve already hidden bars and respect three-button navigation.
  owner.getWindowProperties=()=>({isFullScreen:true});
  owner.getWindowAvoidArea=type=>({topRect:{height:0},bottomRect:{height:type===0?100:0}});
  await bars.showContentOnly('starly');
  await bars.showContentOnly('starly');
  await bars.showContentOnly();
  assert.deepEqual(calls,[['navigation',false],['navigation',true]]);
  calls.length=0;
  owner.getWindowStatus=()=>2;
  await bars.showContentOnly('starly');
  await bars.showContentOnly();
  assert.deepEqual(calls,[]);
  console.log('PASS: scrolling margins, system bars, delayed Back, split screen and prior visibility');
}
checkSystemBars().catch(e=>{console.error(e);process.exitCode=1;});
