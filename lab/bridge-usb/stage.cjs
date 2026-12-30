// Produce a disposable, separately signed USB-only instrumentation build.
// No copying .env, local.properties, root signing configs or runtime databases.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '../..');
const out = path.join(root, 'pc', 'build-rust-usbapp-20261226', 'StarlyUsbLab');
const bundle = 'com.yinhe.starly.usblab';
const read = f => fs.readFileSync(path.join(root, f), 'utf8').replace(/^\uFEFF/,'').replace(/\r/g, '');
const save = (f, body) => {
  const full = path.join(out, f);
  fs.mkdirSync(path.dirname(full), {recursive:true});
  fs.writeFileSync(full, body);
};
const json = (f,v) => save(f, JSON.stringify(v, null, 2)+'\n');
const marker = path.join(out, '.starly-usb-only');
if (fs.existsSync(out) && (!fs.existsSync(marker) || fs.readFileSync(marker,'utf8')!==bundle)) {
  throw Error('unexpected staging directory');
}
for (const seg of ['pc', 'pc/build-rust-usbapp-20261226', path.relative(root,out)]) {
  const p = path.join(root,seg);
  if (fs.existsSync(p) && fs.lstatSync(p).isSymbolicLink()) throw Error('refuse redirection');
}
save('.starly-usb-only', bundle);
const bp = JSON.parse(read('build-profile.example.json5'));
bp.app.products[0].targetSdkVersion='6.1.1(24)';
if (!fs.existsSync(path.join(out,'build-profile.json5'))) json('build-profile.json5',bp);
for (const f of ['AppScope/resources','hvigor/hvigor-config.json5','hvigorfile.ts','oh-package.json5',
  'entry/hvigorfile.ts','entry/obfuscation-rules.txt','entry/oh-package.json5',
  'entry/src/main/cpp','entry/src/main/ets','entry/src/main/resources','entry/src/main/rust/src',
  'entry/src/main/rust/Cargo.toml','entry/src/main/rust/Cargo.lock']) {
  fs.cpSync(path.join(root,f),path.join(out,f),{recursive:true,filter(src) {
    if (fs.lstatSync(src).isSymbolicLink()) throw Error('source symlink: '+src);
    return !['oh_modules','.cxx','target','build','.hvigor'].includes(path.basename(src));
  }});
}
const entry = 'entry/src/main/';
save('entry/build-profile.json5',read('entry/build-profile.json5').replace('["arm64-v8a", "x86_64"]','["arm64-v8a"]'));
const app = JSON.parse(read('AppScope/app.json5'));
if (app.app.bundleName!=='com.yinhe.starly') throw Error('unexpected source bundle');
app.app.bundleName=bundle;
json('AppScope/app.json5',app);
const moduleConfig = JSON.parse(read(entry+'module.json5'));
moduleConfig.module.abilities[0].skills = [moduleConfig.module.abilities[0].skills[0]];
moduleConfig.module.requestPermissions=[{name:'ohos.permission.INTERNET'}];
json(entry+'module.json5',moduleConfig);
for (const f of ['AppScope/resources/base/element/string.json',entry+'resources/base/element/string.json']) {
  const strings=JSON.parse(read(f));
  for (const x of strings.string) {
    if (x.name==='app_name' || x.name==='EntryAbility_label') x.value='Starly USB Lab';
    if (x.name.endsWith('desc')) x.value='只读 USB 性能对照 · 合成任务';
  }
  json(f,strings);
}
if (process.argv.includes('--signing-only')) {
  save(entry+'ets/pages/Index.ets', '@Entry @Component struct Index { build() { Text("USB Lab · 尚未配置") } }\n');
} else {
  require('./instrument.cjs')({read,save,entry,fullList:process.argv.includes('--full-list')});
}
console.log(bundle, out);
