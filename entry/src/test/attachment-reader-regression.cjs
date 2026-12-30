// Runs the actual ArkTS range/response and viewer methods, not a reimplementation.
// Optional --playback uses a disposable Chromium context with all network intercepted.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const cp = require('node:child_process');
const os = require('node:os');
const root = path.resolve(__dirname,'../main/ets');
const ts=require(path.join(process.env.DEVECO_STUDIO_HOME||'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const ctx=vm.createContext({exports:{},require:()=>ctx,console, setTimeout,clearTimeout});
const compile=s=>vm.runInContext(ts.transpileModule(s,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2020}}).outputText,ctx);
const source=p=>fs.readFileSync(path.join(root,p),'utf8');
for(const f of ['model/CodexModels.ets','model/CodexAttachmentRead.ets']){compile(source(f));Object.assign(ctx,ctx.exports);}
const component=source('component/CodexAttachmentViewer.ets');
compile(source('service/CodexResourceService.ets').match(/export const VIDEO_CACHE_LIMIT:[^;]+;/)[0]);
ctx.VIDEO_CACHE_LIMIT=ctx.exports.VIDEO_CACHE_LIMIT;
ctx.fileUri={getUriFromPath:path=>'file://app'+path};
compile(component.slice(component.indexOf('const READER'),component.indexOf('@Component'))+
  '\nclass TestReader {\n'+component.slice(component.indexOf('  aboutToAppear()'),component.indexOf('  @Builder'))+'}\nglobalThis.TestReader=TestReader;');
ctx.files={decodeSource:b=>Buffer.from(b,'base64').toString('utf8')};
class MockResponse {
  constructor(){this.headers={};this.awaiting=new Promise(r=>this.resolve=r);}
  setResponseCode(n){this.code=n;} setReasonMessage(){} setResponseMimeType(t){this.mime=t;}
  setResponseEncoding(){} setResponseData(d){this.data=d;}
  setResponseIsReady(yes){this.pending=!yes;if(yes)this.resolve();}
  setResponseHeader(h){this.headers=Object.fromEntries(h.map(i=>[i.headerKey,i.headerValue]));}
}
ctx.WebResourceResponse=MockResponse;
const base='https://starly-attachment.invalid/';
function reader(resource, wire){
  ctx.remoteInputClient={createRequestId:()=> 'viewer',closeAttachmentReads(){},readCodexAttachment:wire};
  const v=Object.assign(new ctx.TestReader(),{thread:'t',live:false,ready:false,page:0,count:0,generation:0,
    busy:false,failedPage:-1,documentPages:new Map(),nativeMode:false,videoUri:'',videoPath:'',videoProgress:-1,
    getUIContext:()=>({getHostContext:()=>({cacheDir:'/private'})}),
    base64:{decodeSync:b=>Uint8Array.from(Buffer.from(b,'base64'))},resource,controller:{loadUrl(){}},status:''});
  v.aboutToAppear();return v;
}
async function intercepted(v,url,method='GET',range=''){
  const result=v.intercept({getRequestUrl:()=>url,getRequestMethod:()=>method,
    getRequestHeader:()=>range?[{headerKey:'Range',headerValue:range}]:[]});
  if(result?.pending) await result.awaiting;
  return result;
}
const resource=Object.assign(new ctx.CodexResource(),{resourceId:'file',version:'v',size:999999,mimeType:'video/mp4',
  name:'video.mp4',previewKind:'video',previewProtocol:1});
async function exportsTest(){
  const service=source('service/CodexResourceService.ets');
  const methods=service.slice(service.indexOf('  async saveRanges('),service.indexOf('  private async saveBytes('))+
    service.slice(service.indexOf('  private imageFileName('),service.lastIndexOf('\n}'));
  compile('class Exporter {'+methods+'}; globalThis.Exporter=Exporter;');
  let published=null, stage=[], deleted=0, permitted=true, pickerOpens=0;
  ctx.util={generateRandomUUID:()=> 'unit'};
  ctx.picker={DocumentSaveOptions:class{},DocumentViewPicker:class{async save(){pickerOpens++;return permitted?['user-selected']:[]}}};
  ctx.fileIo={OpenMode:{CREATE:1,TRUNC:2,READ_WRITE:4,WRITE_ONLY:8},openSync:p=>({fd:p}),
    write:async(fd,b)=>{assert.match(fd,/starly-(export|video)-unit/);const n=Math.min(b.byteLength,50000);stage.push(Buffer.from(b).subarray(0,n));return n;},
    async copyFile(src,target){assert.equal(target,'user-selected');published=Buffer.concat(stage);},
    closeSync(){},unlinkSync(){deleted++;stage=[];}};
  const e=new ctx.Exporter(); e.base64={decodeSync:s=>Uint8Array.from(Buffer.from(s,'base64'))};
  const original=Buffer.alloc(360000);for(let i=0;i<original.length;i++) original[i]=i%251;
  const read=async(offset,len)=>original.subarray(offset,offset+len).toString('base64');
  assert.equal(e.imageFileName('C:\\work\\截图.webp','webp'),'截图.webp');
  assert.equal(e.imageExtension(Buffer.from('<html>wrong media</html>')),'');
  await e.saveRanges({cacheDir:'/private'},'safe.bin',original.length,read,()=>true,()=>{});
  assert.deepEqual(published,original,'export writes exactly original bytes even with short filesystem writes');assert.equal(deleted,1);
  published=null;
  await assert.rejects(e.saveRanges({cacheDir:'/private'},'safe.bin',original.length,async(o,n)=>o?Promise.reject(Error('断线')):read(o,n),()=>true,()=>{}));
  assert.equal(published,null,'broken transfer never publishes partial bytes');assert.equal(deleted,2);
  permitted=false;await assert.rejects(e.saveRanges({cacheDir:'/private'},'safe.bin',original.length,()=>{throw Error('unexpected read')},()=>true,()=>{}),/取消/);
  assert.equal(deleted,2);assert.equal(pickerOpens,3);
  ctx.files=e;
  const video = {...resource,name:'../../private/clip.mp4',size:original.length};
  const v=reader(video, s=>read(s.offset,s.length));
  assert.equal(v.videoUri,'');
  await v.switchVideo();
  assert.equal(v.videoUri,'file://app/private/starly-video-unit.mp4');
  assert.deepEqual(Buffer.concat(stage), original);
  assert.equal(pickerOpens,3,'temporary playback never publishes to user storage');
  assert.equal(published,null);
  v.aboutToDisappear();assert.equal(deleted,3);
  let unblock;
  const canceled=reader(video, s=>new Promise(resolve=>{unblock=()=>resolve(read(s.offset,s.length));}));
  const pending=canceled.switchVideo();
  await canceled.switchVideo();
  unblock();await pending;
  assert.equal(canceled.nativeMode,false);assert.equal(canceled.videoUri,'');assert.equal(deleted,4);
  const offline=reader(video, async s=>{if(s.offset)throw Error('offline');return read(s.offset,s.length);});
  await offline.switchVideo();
  assert.match(offline.status,/准备失败/);assert.equal(offline.videoUri,'');assert.equal(deleted,5);
  const huge=reader({...video,size:ctx.VIDEO_CACHE_LIMIT+1},()=>assert.fail('must not download a huge movie'));
  assert.equal(huge.canPlayNative(),false);
  await huge.switchVideo();assert.equal(huge.videoUri,'');
  const audio=reader({...video,previewKind:'audio',mimeType:'audio/mpeg',name:'../clip.MP3'},s=>read(s.offset,s.length));
  assert.equal(audio.canPlayNative(),true);
  audio.switchStreaming();
  assert.equal(audio.webPlayback,true);
  await audio.switchVideo();
  assert.equal(audio.webPlayback,false);
  assert.equal(audio.videoUri,'file://app/private/starly-video-unit.mp3');
  assert.deepEqual(Buffer.concat(stage),original);
  assert.equal(pickerOpens,3,'audio cache must never open the save picker');
  await audio.switchVideo();
  assert.equal(deleted,6);
  assert.equal(audio.nativeMode,false);
  audio.aboutToDisappear();
  assert.equal(deleted,6,'released exactly once');
  assert.match(component,/this\.ready && this\.media\(\) && !this\.webPlayback\) \{\s*CodexMediaPlayer\(/);
  assert.match(component,/Video\(\{ src: this\.videoUri \}\)[^]*?\.autoPlay\(false\)/);
}
async function tests(){
  const size=resource.size, block=ctx.ATTACHMENT_RANGE_BYTES;
  const parts=(h)=>{const x=ctx.attachmentRange(h,size);return x&&[x.start,x.end];};
  assert.deepEqual(parts('bytes=0-'),[0,block-1]);assert.deepEqual(parts('bytes=-12'),[size-12,size-1]);
  assert.deepEqual(parts('bytes=999995-9999999'),[999995,size-1]);
  for(const h of ['bytes=999999-','bytes=6-2','bytes=-0','bytes=-','bytes=2-7,10-20','bytes=foo-'])assert.equal(parts(h),undefined);
  const s=Object.assign(new ctx.AttachmentReadSpec(),{resource,offset:size-2,length:100});
  const packet={resourceId:'file',version:'v',previewMode:'range',total:size,offset:s.offset,size:2,data:'YWI='};
  assert.equal(ctx.attachmentReplyData(s,packet),'YWI=');
  for(const bad of [{version:'old'},{resourceId:'wrong'},{offset:0},{total:size+1},{data:'YQ'},{size:1},{previewMode:'document'}])
    assert.throws(()=>ctx.attachmentReplyData(s,{...packet,...bad}));
  let requests=[];
  let v=reader(resource,async spec=>{requests.push(spec);return Buffer.alloc(spec.length,5).toString('base64');});
  assert.equal(requests.length,0);assert.match(v.html,/preload="none"/);assert.doesNotMatch(v.html,/\bautoplay\b/);
  assert.equal((await intercepted(v,base+'media','HEAD')).headers['Content-Length'],String(size));
  assert.equal((await intercepted(v,base+'media','POST')).code,405);
  assert.equal((await intercepted(v,base+'media','GET','bytes=9999999-')).code,416);
  assert.equal((await intercepted(v,'https://anything.example/')).code,403);assert.equal(requests.length,0);
  const res=await intercepted(v,base+'media','GET','bytes=999990-');assert.equal(res.code,206);
  assert.equal(res.data.byteLength,9);assert.equal(requests[0].thread,'t');
  assert.equal(res.headers['Content-Range'],'bytes 999990-999998/999999');
  let finish; v=reader({...resource,previewKind:'pdf'},()=>new Promise(resolve=>finish=resolve));
  v.aboutToDisappear();finish(Buffer.from(JSON.stringify({count:1,index:0,html:'old',title:'never'})).toString('base64'));
  await new Promise(resolve=>setImmediate(resolve));assert.equal(v.ready,false,'a closed task cannot reopen from a late packet');
  const pageReads=[];
  v=reader({...resource,previewKind:'pdf'},async spec=>{
    pageReads.push(spec.page);
    if(spec.page===2 && pageReads.filter(i=>i===2).length===1) throw Error('网络波动');
    return Buffer.from(JSON.stringify({count:4,index:spec.page,title:'PDF',html:'page '+spec.page})).toString('base64');
  });
  await new Promise(resolve=>setImmediate(resolve));
  await v.loadPage(1);await v.loadPage(0);
  assert.deepEqual(pageReads,[0,1],'return to a known page without another network read');
  await v.loadPage(2);assert.equal(v.page,0,'failed navigation keeps the visible page');
  assert.equal(v.failedPage,2,'retry targets the failed page, not the visible page');
  await v.loadPage(v.failedPage);assert.equal(v.page,2);
  await v.loadPage(3);assert.equal(v.documentPages.size,3);
  v.aboutToDisappear();assert.equal(v.documentPages.size,0,'no cross-view cache');
  for(const name of ['out.exe','out.apk','out.hap']) {
    v=reader({...resource,previewKind:'info',name},()=>{throw Error('metadata is local');});assert.equal(v.ready,false);assert.match(v.status,/文件信息/);
  }
  assert.match(component,/incognitoMode:true/);assert.match(component,/\.javaScriptAccess\(false\)\.fileAccess\(false\)/);
  assert(!component.includes('javaScriptProxy'));assert.match(component,/request\.deny\(\)/);
  assert.match(component,/if \(this\.saving\) return/);
  await exportsTest();
  console.log('PASS: authenticated bounded reads, stale replies, no autoplay or implicit save, restricted document & separate web view');
}
async function playback(){
  const pl=require(process.env.STARLY_PLAYWRIGHT_MODULE||'playwright');
  const browser=await pl.chromium.launch({channel:'msedge',headless:true,args:['--autoplay-policy=no-user-gesture-required']});
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'starly-playback-')); const videoFile=path.join(tmp,'clip.webm');
  const mp4File=path.join(tmp,'recording.mp4');
  try{
    const wave=Buffer.alloc(44+44100*2*120);
    wave.write('RIFF');wave.writeUInt32LE(wave.length-8,4);wave.write('WAVEfmt ',8);wave.writeUInt32LE(16,16);
    wave.writeUInt16LE(1,20);wave.writeUInt16LE(1,22);wave.writeUInt32LE(44100,24);wave.writeUInt32LE(88200,28);
    wave.writeUInt16LE(2,32);wave.writeUInt16LE(16,34);wave.write('data',36);wave.writeUInt32LE(wave.length-44,40);
    cp.execFileSync('ffmpeg',['-hide_banner','-loglevel','error','-f','lavfi','-i','testsrc2=size=320x180:rate=16','-t','18','-c:v','libvpx','-deadline','realtime','-b:v','420k','-an',videoFile],{windowsHide:true,timeout:40000});
    // Keep moov at the end (common for phone recordings), forcing a tail range read.
    cp.execFileSync('ffmpeg',['-hide_banner','-loglevel','error','-f','lavfi','-i','testsrc2=size=320x180:rate=16','-t','18',
      '-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-preset','veryfast','-g','16','-b:v','420k','-an',mp4File],
      {windowsHide:true,timeout:45000});
    for(const [kind,mime,bytes] of [['audio','audio/wav',wave],['video','video/webm',fs.readFileSync(videoFile)],
      ['video','video/mp4',fs.readFileSync(mp4File)]]){
      const page=await browser.newPage();
      let nr=0;const offsets=[];
      const v=reader({...resource,size:bytes.length,mimeType:mime,previewKind:kind},async spec=>{
        if (spec.mode==='poster') return '/9j/2Q=='; // optional thumbnail, never counted as movie data
        nr++; offsets.push(spec.offset);assert(spec.length<=ctx.ATTACHMENT_RANGE_BYTES);
        return bytes.subarray(spec.offset,spec.offset+spec.length).toString('base64');
      });
      await page.route('**/*',async route=>{
        const rq=route.request(), h=await rq.allHeaders();
        const r=await intercepted(v,rq.url(),rq.method(),h.range);
        await route.fulfill({status:r.code,contentType:r.mime,headers:r.headers,
          body:typeof r.data==='string'?r.data:Buffer.from(r.data)}).catch(()=>{});
      });
      await page.goto(base+'view/0');assert.equal(nr,0,'opening the viewer must not fetch the clip');
      await page.locator(kind).evaluate(el=>el.play());await page.waitForFunction(k=>document.querySelector(k).currentTime>0.1,kind,{timeout:15000});
      const duration=await page.locator(kind).evaluate(el=>el.duration);
      assert(duration>10);await page.locator(kind).evaluate(el=>{el.pause();el.currentTime=el.duration*.83;});
      await page.waitForFunction(k=>{const m=document.querySelector(k);return !m.seeking&&m.currentTime>m.duration*.8},kind,{timeout:9000});
      assert(offsets.some(n=>n>0));assert(await page.locator(kind).evaluate(el=>el.paused));
      console.log('PASS: Chromium '+mime+' no prefetch, play, pause and 83% seek ('+nr+' bounded reads)');
      await page.close();v.aboutToDisappear();
    }
  }finally{await browser.close();for(const f of [videoFile,mp4File])if(fs.existsSync(f))fs.unlinkSync(f);fs.rmdirSync(tmp);}
}
tests().then(()=>process.argv.includes('--playback')?playback():undefined).catch(e=>{console.error(e);process.exitCode=1;});
