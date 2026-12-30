const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/SpeechService.ets'), 'utf8');
const engines = [], mics = [], results = [], errors = [];
let delayEngine, delayMic, delayStop;
const tick = () => new Promise(resolve => setImmediate(resolve));
const context = vm.createContext({exports:{}, audio:{
  AudioSamplingRate:{}, AudioChannel:{}, AudioSampleFormat:{}, AudioEncodingType:{}, SourceType:{},
  async createAudioCapturer() {
    const mic = {releases:0, starts:0, on(_,fn){ this.read=fn; }, off(){},
      async start(){this.starts++;}, async stop(){if(delayStop) await delayStop;},
      async release(){this.releases++;}};
    mics.push(mic);
    if (delayMic) await delayMic;
    return mic;
  }
}, speechRecognizer:{async createEngine() {
  const engine = {closed:0, finishes:0, writes:0,
    setListener(listener){this.listener=listener;}, startListening(){},
    shutdown(){this.closed++;}, finish(){this.finishes++;}, writeAudio(){this.writes++;}};
  engines.push(engine);
  if(delayEngine) await delayEngine;
  return engine;
}}});
vm.runInContext(ts.transpileModule(source.replace(/^import .*$/gm,''),{compilerOptions:{
  target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText,context);
const service = context.exports.default;
service.setListener({onStateChanged(){},onResult:text=>results.push(text),onError:msg=>errors.push(msg)});
const result = (engine,text) => engine.listener.onResult('id',{result:text,isFinal:true});
(async () => {
  assert(await service.start());
  await service.stop();
  assert.equal(engines[0].finishes,1);
  result(engines[0],'final');
  engines[0].listener.onComplete('id','');
  assert.deepEqual(results,['final'],'a normal stop still accepts the final transcript');
  assert(await service.start());
  let resume;
  delayStop = new Promise(resolve=>resume=resolve);
  const stopping = service.stop();
  await service.release();
  delayStop = null;
  assert(await service.start());
  const current = engines[2];
  result(engines[1],'wrong task');
  engines[1].listener.onComplete('id','');
  engines[1].listener.onError('id',1,'stale error');
  mics[1].read(new ArrayBuffer(1280));
  resume();
  await stopping;
  assert.deepEqual(errors,[]);
  assert.equal(current.writes,0);
  assert.equal(current.closed,0);
  assert.equal(current.finishes,0);
  result(current,'current');
  assert.deepEqual(results,['final','current']);
  current.listener.onError('id',2,'interrupted');
  await tick();
  assert.equal(mics[2].releases,1,'an engine error releases the microphone');
  assert.equal(errors.length,1);
  for (const stage of ['engine','mic']) {
    const delay = new Promise(resolve=>resume=resolve);
    if(stage==='engine') delayEngine=delay;
    else delayMic=delay;
    const starting=service.start();
    await tick();
    await service.release();
    resume();
    assert.equal(await starting,false);
    assert.equal(engines.at(-1).closed,1);
    if(stage==='mic'){
      assert.equal(mics.at(-1).starts,0);
      assert.equal(mics.at(-1).releases,1);
    }
    delayEngine=delayMic=null;
  }
  console.log('PASS: late voice callbacks, old stops, failed sessions and canceled microphone acquisition');
})().catch(error=>{console.error(error);process.exitCode=1;});
