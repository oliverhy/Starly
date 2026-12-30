'use strict';
// Use the app's ArkTS, not a handwritten JavaScript reimplementation.
// Transpilation runs in the parent, not in either timed worker.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const root = path.resolve(__dirname, '../../entry/src/main/ets');
const dir = path.resolve(__dirname, 'target/ark');
const hashes = {};

function read(file) {
  const src = fs.readFileSync(path.join(root, file), 'utf8');
  hashes[file] = crypto.createHash('sha256').update(src).digest('hex');
  return src.replace(/\r\n/g, '\n');
}
function method(src, name) {
  const start = src.indexOf('  private ' + name + '(');
  const end = src.indexOf('\n  }', start);
  if (start < 0 || end < 0) throw Error('Missing ArkTS method ' + name);
  return src.slice(start, end + 4);
}

function prepare() {
  const ts = require(process.env.STARLY_TYPESCRIPT || path.join(
    process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
    'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
  fs.mkdirSync(dir, {recursive: true});
  function compile(name, src) {
    const output = ts.transpileModule(src, {reportDiagnostics: true, compilerOptions: {
      target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, experimentalDecorators: true
    }});
    if (output.diagnostics?.length) throw Error(output.diagnostics.map(d => d.messageText).join('\n'));
    fs.writeFileSync(path.join(dir, name + '.js'), output.outputText);
  }
  for (const name of ['CodexModels', 'CodexMarkdown', 'CodexTimeline']) {
    compile(name, 'const Observed = (type: any) => type;\n' + read('model/' + name + '.ets'));
  }
  compile('LiveTextReducer', read('service/LiveTextReducer.ets'));
  const page = read('pages/Index.ets');
  const remote = read('service/RemoteInputClient.ets');
  const selected = ['cloneCodexMessage', 'equivalentCodexMessage', 'resolveCodexMessageIdentity',
    'deduplicateCodexMessages'].map(name => method(page, name));
  compile('Driver', [
    "const {CodexMessage, CodexResource, CodexInlineRange, codexMessageImageCount} = require('./CodexModels');",
    "const {CodexMessageIndex, isSettledCodexTurn, removeShadowedCodexCommands} = require('./CodexTimeline');",
    'export class Driver {', ...selected, method(remote, 'acceptSyncStream'),
    "syncStreamSequence = 0; syncStreamId = ''; retiredSyncStreams = []; watchNeedsRetry = false;",
    'recoveries = 0; scheduleSyncRecovery() {this.recoveries++;}', '}'
  ].join('\n'));
  return {hashes, typescript: ts.version};
}
module.exports = {prepare};
