'use strict';
// Fixed, synthetic data only. Sizes describe input work, never real threads.
const paragraph = '长任务状态核对 🛰️：已完成第 3 轮，继续检查连接、时间线以及附件预览。';
const resource = {kind:'inlineImage', title:'演示图', inlineRanges: [
  {kind:'image', start:0, length:2, imageIndex:0},
  {kind:'image', start:10000, length:7, imageIndex:1},
  {kind:'link', start:-1, length:2}
]};
function rows(turns) {
  const out=[];
  for (let n=0;n<turns;n++) {
    const common = {turnId:'turn-'+n, turnState:'completed',timestamp:1700000000+n*20};
    const put=(id,role,text,spec={})=>out.push({...common,id:id+'-'+n,role,text,...spec});
    put('ask','user','继续检查并优化。');
    put('lead','assistant',paragraph,{phase:'commentary'});
    for(let j=0;j<6;j++) {
      put('tool'+j,'activity','读取运行状态',{activityKind:'command',
        activityStatus:j===5 && n%7===0?'failed':'completed',activityDetailVersion:1,
        activityDetail:'offline sample '+j+' 日志行\n'.repeat(10)});
      if(j===2) put('progress','assistant','已完成局部核查。',{phase:'commentary',aliases:['tmp-'+n]});
    }
    put('reply','assistant','🌍 '+paragraph.repeat(7)+'\n```rs\nfn hello() {}\n```',
      {phase:'final_answer',renderKey:'r-'+n, aliases:['event-'+n],
        ...(n%3===0?{images:['data:image/png;base64,'+'a'.repeat(800)],resources:[resource,
          {name:'readme.md',resourceId:'res-'+n,line:23,previewProtocol:1},
          {kind:'web',url:'https://example.invalid/'},{}]}:{})});
  }
  return out;
}
const wire=(messages,extra={})=>({kind:'parse',wire:JSON.stringify({
  id:'offline',title:'Starly 基准测试',status:'idle',revision:71,updatedAt:1700000253,
  historyCursor:'window',goal:{goalId:'1',objective:'检查进度',tokensUsed:225},
  messages,activities:[{kind:'plan',title:'核对结果'}],...extra
})});

function history(turns, parse) {
  const prior = parse({messages:rows(turns)}).messages;
  const page = parse({messages:rows(turns+2).slice(Math.floor(turns/2)*10)}).messages;
  for (let i=0;i<page.length-10;i+=10) {
    [page[i+2],page[i+3]]=[page[i+3],page[i+2]];
    if (i%30===0) {
      const m=page[i+9];
      page[i+9]={...m,id:'canonical-'+m.id,aliases:[m.id,...m.aliases]};
    }
  }
  return {kind:'merge',prior,page};
}

function edgeHistory(parse) {
  const m=(id,fields={})=>({id,role:'assistant',phase:'final_answer',turnId:'x',
    timestamp:1700000201,text:'中文😀',turnState:'active',...fields});
  const cmd = {role:'activity',activityKind:'command',activityStatus:'running'};
  const user = {role:'user',text:'重复文字'};
  const prior=[
    m('local-old',{...user,deliveryState:'sent'}),m('server',user),
    m('local-open',{...user,deliveryState:'native_queued',timestamp:1700000220}),
    m('activity-item-x',{...cmd,aliases:['activity-command-x']}),
    m('draft',{text:'这是比最终结果更长的旧草稿……'}),
    m('withMedia',{images:['img'],resources:[resource]}),
    m('a',{aliases:['shared'],text:'第一条'}),m('b',{aliases:['shared'],text:'第二条'}),
    m('1133557799aabbccddeeff00',{text:'兼容历史'}),
    m('status',{...cmd,activityStatus:'failed'}),
    m('former',{turnState:'completed',text:'结束'}),m('first',{...user,turnId:'one'})
  ];
  const page=[
    m('final',{text:'完成',aliases:['draft'],turnState:'completed'}),
    m('activity-command-x',{...cmd,text:'命令完成',activityStatus:'completed',turnState:'completed'}),
    m('draft',{text:'迟到的旧草稿'}),m('withMedia',{text:'中文😀 流式追加'}),
    m('second',{...user,turnId:'two'}),m('canonical',{text:'兼容历史'}),
    m('b2',{aliases:['shared'],text:'第二条更新'}),
    m('former',{text:'结束之前的长草稿'}),m('status',cmd),
    m('hidden',{role:'user',text:'<external_codex_apps_open_page> hidden'})
  ];
  return {kind:'merge',prior:parse({messages:prior}).messages,page:parse({messages:page}).messages};
}

function markdown(text,step) {
  const chars=Array.from(text),texts=[];
  let s='';
  for(let i=0;i<chars.length;i+=step) {s+=chars.slice(i,i+step).join('');texts.push(s);}
  return {kind:'markdown',texts};
}

function stream(count, damaged=false) {
  const frames=[];
  let seq=0,channel='A',text='初始文本🟢',key='k0';
  const emit=(messages,mode='delta')=>frames.push({id:'t',syncStreamId:channel,
    syncStreamSeq:++seq,updateMode:mode,messages});
  const full=()=>emit([{id:'m',role:'assistant',text,renderKey:key}],'latest');
  const append=(delta,overrides={})=>{
    const next='k'+(seq+1);
    emit([{id:'m',role:'assistant',text:'',textAppend:delta,textBaseLength:text.length,
      textBaseTail:Array.from(text.slice(-16)).slice(-6).join(''),textBaseRenderKey:key,renderKey:next,...overrides}]);
    key=next;text+=delta;
  };
  full();
  for(let i=0;i<count;i++) {
    append(i%4===0?' 流式输出 🌏': ' abcdef-0123456789');
    if (!damaged) continue;
    if (i%53===0) frames.push(structuredClone(frames.at(-1)));
    if (i%67===0) {seq++;append('gap',{textBaseLength:3});append('no-base');full();}
    if (i%77===0) {append('bad-key',{textBaseRenderKey:'no'});full();}
    if (i%93===0) {const late=structuredClone(frames.at(-1));channel='replaced-'+i;seq=0;full();frames.push(late);}
  }
  return {kind:'stream',frames};
}

module.exports = function cases() {
  const {parseCodexThread:parse}=require('./target/ark/CodexModels');
  const md='## 状态 😀\r\n\r\n'+paragraph+'\n\n- [x] 已完成\n  内容延续\n- [ ] 等待\n\n'+
    '> 注意测试\n\n| 任务 | 用时 |\n|:---|---:|\n| **首屏** | `a|b` |\n| 另\\|一项 | 3 秒 |\n\n---\n\n';
  const code=Array.from({length:1000},(_,i)=>'    let step_'+i+' = "读取 '+i+'";\n').join('');
  const edge=markdown(md+'标题\n=====\n\n1. 首项\n  2) 子项\n\n正文 :codex-annotation{index="1"}\n\n'+
    '~~~python\nprint("🙂")\n~~~\n\n````js\n```\n````\n\n完成。',3);
  edge.texts.push('较短修订','新正文\n\n```rs\n','新正文\n\n```rs\n1\n```','新正文\n\n```rs\n1\n```not yet');
  const bad=stream(100,true);
  const frame=(messages,updateMode='delta')=>({id:'t',messages,updateMode});
  const row={role:'assistant',id:'r',text:'test'};
  const patch={...row,text:'',textBaseLength:4,textBaseTail:'st',textAppend:'追加'};
  bad.frames.push(frame(Array.from({length:65},(_,i)=>({...row,id:String(i)})),'latest'),
    frame([{...patch,id:'0'}]),frame([row],'latest'),frame([{...patch,textBaseTail:'bad'}]),
    frame([row],'latest'),frame([patch, {...patch,id:'unseen'}]),frame([patch]),
    frame([{...row,text:'x'.repeat(131072)}],'latest'),
    frame([{...patch,textBaseTail:'x',textBaseLength:131072}]),
    frame([row],'latest'),frame([patch,{...patch,textBaseLength:6,textBaseTail:'追加',textAppend:'第二段'}]));
  const marker={role:'assistant',phase:'commentary',turnId:'live'};
  const tests={
    'parse-open':wire(rows(5)),
    'parse-long':wire(rows(400)),
    'merge-page':history(10,parse),
    'merge-long':history(400,parse),
    'md-mixed':markdown(md.repeat(16),24),
    'md-code':markdown('以下是示例。\n\n```rust\n'+code+'```\n\n完成。',96),
    'stream-clean':stream(768),
    'stream-replay':stream(768,true)
  };
  const edges={
    'parse-delta':{kind:'parse',wire:JSON.stringify({id:'a',updateMode:'delta',completedTurnId:'done',activities:[{}]})},
    'parse-edge':wire([{...marker,text:' ::browser-complete{title=" 浏览器测试 "}'},
      {...marker,text:'::brow'}, {...marker,text:'    ::browser-complete{title="代码"}'},
      {id:'local-a',role:'user',deliveryState:'unconfirmed'},
      {id:'confirmed',role:'user',deliveryState:'delivered',imageCount:-1},
      {role:'assistant',phase:'other',text:'🌎',images:['1'],resources:[resource,
        {kind:'inlineImage',inlineRanges:Array(130).fill({kind:'link',start:0,length:1})},
        {unavailableReason:'missing',line:-3}]}],{activeTurnId:'live'}),
    'merge-edge':edgeHistory(parse),'md-edge':edge,'stream-edge':bad
  };
  return {tests,edges};
};
