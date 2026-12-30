// Exercise the native conversation's layout and outline methods; no devices, storage, or network.
const fs=require('node:fs'), path=require('node:path'), vm=require('node:vm'), assert=require('node:assert/strict');
const base=path.join(__dirname,'../main/ets');
const ts=require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const compile=s=>ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText;
const models={};
vm.runInNewContext(compile(fs.readFileSync(path.join(base,'model/CodexModels.ets'),'utf8')),{exports:models});
const context=vm.createContext({exports:{}, Observed:value=>value, require:id=>{assert.equal(id,'./CodexModels');return models;}, ScrollAlign:{START:0}});
vm.runInContext(compile(fs.readFileSync(path.join(base,'model/CodexStudioOutline.ets'),'utf8')),context);
const outline=context.exports.studioOutline;
const message=(id,role,turnId)=>({id,role,turnId,resources:[],images:[],aliases:[],deliveryState:''});
const old=message('old','activity','last');old.resources.push({resourceId:'stale',kind:'file'});
const u=message('u','user','now'), a=message('a','activity','now'), b=message('b','assistant','now');
const source={resourceId:'source',kind:'file',name:'index.ets'};
a.resources=[source]; b.resources=[source,{kind:'web',url:'https://example.invalid'}];b.images=['local-preview'];
const canceled=message('local-x','user','other');canceled.deliveryState='canceled';
const sum=outline([old,u,a,b,canceled]);
assert.deepEqual([sum.firstId,sum.activityId,sum.attachmentId],['u','a','a']);
assert.deepEqual(Array.from(sum.files,f=>f.label),['index.ets','对话图片 1']);
assert.equal(outline([canceled]).files.length,0);
const closed=message('local-closed','user','old');closed.deliveryState='unconfirmed';
assert.equal(outline([closed]).firstId,'');
const restored=outline([old,u,a,b,closed]);
assert.deepEqual([restored.firstId,restored.activityId,restored.attachmentId],['u','a','a']);
assert.deepEqual(Array.from(restored.files,f=>f.label),['index.ets','对话图片 1']);
assert.equal(outline([Object.assign(message('real','user','real-turn'),{deliveryState:'unconfirmed'}),closed]).firstId,'real');
assert.equal(outline([old, message('new','assistant','next')]).firstId,'new','partial history must not include previous turn');
assert.equal(outline([old,message('x','user',''),message('y','assistant','')]).firstId,'x');
const page=fs.readFileSync(path.join(base,'pages/Index.ets'),'utf8');
function method(name,text=page){const a=text.search(new RegExp('^  (?:private )?'+name+'\\(','m')), b=text.indexOf('\n  }',a);assert(a>=0&&b>a,name);return text.slice(a,b+4);}
const methods=['mainShellWidth','useTwoPaneCodexLayout','codexSidebarWidth','showInlineStudio','codexStudioWidth',
  'studioRailVisible','studioDrawerVisible','codexChatBubbleWidth','codexChatBubbleContentWidth','studioJumpTo','studioPendingApprovals',
  'titleConnectionLabel','buildTitleConnectionStatus','preserveStudioActivity','isCodexTurnProcessExpanded'];
const bubblePadding=page.match(/^const CODEX_USER_BUBBLE_HORIZONTAL_PADDING: number = \d+;/m);
assert(bubblePadding,'bubble wrapper and content share a padding constant');
vm.runInContext(compile(bubblePadding[0]+'\nclass Shell {'+methods.map(name=>method(name)).join('\n')+'};this.Shell=Shell'),context);
vm.runInContext(compile(fs.readFileSync(path.join(base,'model/CodexTimeline.ets'),'utf8')),context);
context.codexTimelineIndexOf=context.exports.codexTimelineIndexOf;
const h=new context.Shell();
Object.assign(h,{layoutViewportWidth:390,mainSectionViewportWidth:354,isCodexConversationOpen:true,
  codexStudioBrowseTasks:false,selectedCodexTaskId:'t',mainSection:'codex',taskEngine:'codex',codexStudioDrawer:true});
assert.equal(h.codexStudioWidth(),390);assert(h.studioDrawerVisible());assert(!h.studioRailVisible());
h.codexFilePanelOpen=true;
assert.equal(h.codexChatBubbleWidth(),(390-32)*.92);
h.layoutViewportWidth=768;h.mainSectionViewportWidth=736;
assert.equal(h.codexStudioWidth(),768);assert(!h.studioRailVisible());
assert(h.codexChatBubbleWidth()<420,'file inspector leaves a usable adjacent transcript on tablets');
for (const width of [320, 390, 768, 1390]) {
  h.layoutViewportWidth=width; h.mainSectionViewportWidth=width-36;
  const bubble=h.codexChatBubbleWidth(), inner=h.codexChatBubbleContentWidth();
  assert(inner>0 && Math.abs(bubble-inner-28)<1e-8,
    'message text must fit between both 14vp insets at viewport width '+width);
}
h.layoutViewportWidth=1390;h.mainSectionViewportWidth=1294;h.isCodexConversationOpen=false;
assert(h.showInlineStudio());assert(h.studioRailVisible());assert(!h.studioDrawerVisible());
h.codexStudioBrowseTasks=true;assert(!h.studioRailVisible());assert(!h.showInlineStudio());
h.approvalQueue=[{id:'foreign',threadId:'other'},{id:'mine',threadId:'t'}];
assert.deepEqual(Array.from(h.studioPendingApprovals(),x=>x.id),['mine']);
h.selectedCodexTaskId='';assert.equal(h.studioPendingApprovals().length,0);
let position=-1, remembered='';
const anchorTicks=[],aligned=[];
context.setTimeout=fn=>anchorTicks.push(fn);
Object.assign(h,{codexChatUserBrowsing:true,codexExpandedTurnItemIds:[],codexHistoryTouchId:-1,studioJumpGeneration:0,
  alignStudioActivity:(...args)=>aligned.push(args)});
h.pauseCodexChatFollowing=()=>{};h.rememberCodexHistoryReadTarget=id=>remembered=id;
const target={id:'b2',role:'activity',aliases:['a']};
h.codexHistoryHasMore=true;h.codexDisplayedRows=[{kind:'message',items:[u]},{kind:'process',items:[target,b]}];
h.codexChatScroller={scrollToIndex:i=>position=i,getItemRect:()=>({height:0})};h.studioJumpTo('a',true);h.studioJumpTo('a',true);
assert.equal(position,1);assert.equal(remembered,'a');assert.deepEqual([...h.codexExpandedTurnItemIds],['a']);
assert(h.isCodexTurnProcessExpanded({items:[target]}),'keep the requested split group open, not its former tail');
h.codexDisplayedRows.splice(1,1,{kind:'message',items:[u]},{kind:'process',items:[target]},{kind:'process',items:[b]});
h.preserveStudioActivity();anchorTicks.shift()();
assert.equal(position,2);assert.equal(aligned.at(-1)[0],'b2');assert.equal(aligned.at(-1)[3],false);
h.preserveStudioActivity();h.studioJumpGeneration++;position=-1;anchorTicks.shift()();
assert.equal(position,-1,'a manual gesture cancels anchor repair');
h.codexDisplayedRows=[];h.preserveStudioActivity();assert.equal(h.studioReadAnchor,'');
assert(page.includes('this.codexFilePanelOpen && this.codexStudioWidth() >= 700'));
assert(page.includes('this.codexFilePanelOpen && this.codexStudioWidth() < 700'));
// Exercise the shared artwork and the real home builder as the route changes.
// A reachable gateway alone must not light the dot for an offline PC.
const drawn=[];
let props, pairingOpens=0;
const pill=fs.readFileSync(path.join(base,'component/CodexConnectionPill.ets'),'utf8');
vm.runInContext(compile(fs.readFileSync(path.join(base,'model/CodexConnectionMotion.ets'),'utf8')),context);
const motion=context.exports.codexConnectionMotion;
vm.runInContext(compile('class Art{'+method('connectionArtwork',pill)+'}this.Art=Art;'),context);
Object.assign(context,{$r:id=>id,CodexConnectionPill:value=>{props=value;}});
const artwork=Object.assign(new context.Art(),{baseArtwork:item=>{drawn.push(item);}});
h.togglePairingPanel=()=>{pairingOpens++;};
const home=()=>{
  drawn.length=0;
  h.buildTitleConnectionStatus();
  artwork.label=props.label;
  artwork.connectionArtwork();
  return drawn.length ? [...drawn] : [motion(props.label).symbol];
};
const lan='app.media.studio_lan_online', wan='app.media.studio_wan_online';
const pcOff='app.media.studio_pc_offline', relayOff='app.media.studio_relay_disconnected';
assert.equal((page.match(/CodexConnectionPill\(\{/g)||[]).length,2);
assert.match(page,/motionAllowed: showBack === this\.isCodexConversationOpen,[\s\S]*?actionLabel: '连接与任务详情',[\s\S]*?\.bindPopup\(this\.codexStatusDetailsVisible/);
Object.assign(h,{hasPairingConfiguration:()=>true, isConnected:true, activeConnectionTransport:'lan',
  connectionMode:'lan', connectionPhase:'', selectedGatewayDeviceOnline:()=>true,
  isCodexConversationOpen:false, codexStudioBrowseTasks:true});
assert.equal(h.titleConnectionLabel(),'局域网在线');assert.deepEqual(home(),[lan]);
assert.equal(props.actionLabel,'电脑连接与配对');assert.equal(props.motionAllowed,true);
props.onOpen();assert.equal(pairingOpens,1);
h.isCodexConversationOpen=true;home();assert.equal(props.motionAllowed,false,'the home animator stops behind a full task');
h.isCodexConversationOpen=false;h.codexStudioBrowseTasks=false;h.selectedCodexTaskId='t';
home();assert.equal(props.motionAllowed,false,'the home animator stops when the inline detail owns the header');
h.codexStudioBrowseTasks=true;
h.activeConnectionTransport='gateway';assert.equal(h.titleConnectionLabel(),'公网在线');assert.deepEqual(home(),[wan]);
h.activeConnectionTransport='lan';assert.deepEqual(home(),[lan],'route recovery restores the existing LAN artwork');
h.activeConnectionTransport='gateway';
h.selectedGatewayDeviceOnline=()=>false;assert.equal(h.titleConnectionLabel(),'电脑离线');assert.deepEqual(home(),[pcOff]);
h.isConnected=false;h.selectedGatewayDeviceOnline=()=>true;
assert.equal(h.titleConnectionLabel(),'中继未连接');assert.deepEqual(home(),[relayOff],'cached PC presence is not an online connection');
h.activeConnectionTransport='lan';assert.equal(h.titleConnectionLabel(),'电脑离线');assert.deepEqual(home(),[pcOff]);
h.activeConnectionTransport='none';h.connectionMode='auto';
assert.deepEqual(home(),[relayOff],'automatic mode without a connected route has no usable relay');
h.connectionMode='lan';assert.deepEqual(home(),[pcOff],'LAN-only mode without a route shows the offline computer');
h.activeConnectionTransport='lan';
h.isConnected=true;assert.deepEqual(home(),[lan]);
h.activeConnectionTransport='gateway';assert.deepEqual(home(),[wan]);
h.isConnected=false;
h.connectionPhase='timeout';assert.equal(h.titleConnectionLabel(),'连接超时');assert.deepEqual(home(),['!']);
h.connectionPhase='auth-failed';assert.deepEqual(home(),['!']);
h.connectionPhase='failed';assert.equal(h.titleConnectionLabel(),'连接中断');assert.deepEqual(home(),['!']);
h.connectionPhase='gateway-unpaired';assert.equal(h.titleConnectionLabel(),'公网未配对');assert.deepEqual(home(),['•']);
h.connectionPhase='switching';assert.equal(h.titleConnectionLabel(),'正在切换');assert.deepEqual(home(),['•']);
h.hasPairingConfiguration=()=>false;assert.equal(h.titleConnectionLabel(),'未配对');assert.deepEqual(home(),['•']);
for (const id of [lan,wan,pcOff,relayOff]) {
  const svg=fs.readFileSync(path.resolve(base,'../resources/base/media/'+id.split('.').pop()+'.svg'),'utf8');
  assert.match(svg,/viewBox="0 0 16 16"/);
}
console.log('PASS: real turn outline, safe approval scope, shared connection pill and artwork, stable phone/tablet/desktop layout');
