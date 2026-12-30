const fs = require('fs');
const path = require('path');
const assert = require('assert/strict');

const projectRoot = path.resolve(__dirname, '../../..');
const page = fs.readFileSync(
  path.join(projectRoot, 'entry/src/main/ets/pages/Index.ets'), 'utf8');
const appProfile = fs.readFileSync(
  path.join(projectRoot, 'AppScope/app.json5'), 'utf8');
const readme = fs.readFileSync(path.join(projectRoot, 'README.md'), 'utf8');

const versionName = appProfile.match(/"versionName"\s*:\s*"([^"]+)"/)[1];
const versionCode = Number(appProfile.match(/"versionCode"\s*:\s*(\d+)/)[1]);

assert(page.includes(`@State appVersionName: string = '${versionName}'`));
assert(page.includes(`@State appVersionCode: number = ${versionCode}`));
assert(page.includes('bundleManager.getBundleInfoForSelfSync('));
assert(page.includes('this.buildAppInfoCard()'));
assert(page.includes("Text('关于 Starly')"));
assert(page.includes("'更新日志 ›'"));
assert(readme.includes('**v' + versionName + '**'));
assert.equal(versionName, '2.1.45');
assert.equal(versionCode, 2104500);
const notes244Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.44', '2026-12-23'");
const currentNotes = page.indexOf(`this.buildAppReleaseNotesEntry('${versionName}', '2026-12-23'`);
const notes240Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.40', '2026-12-23'");
const notes241Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.41', '2026-12-23'");
const notes242Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.42', '2026-12-23'");
const notes243Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.43', '2026-12-23'");
assert(currentNotes >= 0 && currentNotes < notes243Start && notes243Start < notes242Start && notes242Start < notes241Start && notes241Start < notes240Start);
assert(currentNotes < notes244Start && notes244Start < notes243Start);
for (const key of ['手机优先','2 分钟','原轮次']) assert(page.slice(currentNotes,notes244Start).includes(key));
for (const key of ['提问','隐藏','需要处理','原轮次']) assert(page.slice(notes244Start,notes243Start).includes(key));
for (const key of ['历史翻页','流式输出','运行中','Markdown','消息去重']) assert(page.slice(notes243Start,notes242Start).includes(key));
for (const key of ['混选','断点续传','1 GB','200 MB','抽帧']) assert(page.slice(notes242Start,notes241Start).includes(key));
for (const key of ['单条核对','在线 20 秒','不重发']) assert(page.slice(notes241Start,notes240Start).includes(key));
const notes239Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.39', '2026-12-22'");
assert(currentNotes < notes239Start);
for (const key of ['发送前检查连接','结果未知','预选下一轮','关闭按钮','历史同步']) {
  assert(page.slice(notes240Start, notes239Start).includes(key), key);
}
const notes236Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.36', '2026-12-22'");
const notes235Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.35', '2026-12-22'");
const notes234Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.34', '2026-12-21'");
const notes233Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.33', '2026-12-21'");
const notes232Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.32', '2026-12-21'");
const notes231Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.31', '2026-12-21'");
const notes230Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.30', '2026-12-20'");
const notes229Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.29', '2026-12-20'");
const notes228Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.28', '2026-12-20'");
const notes227Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.27', '2026-12-20'");
const notes226Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.26', '2026-12-20'");
const notes225Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.25', '2026-12-20'");
const notes224Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.24', '2026-12-20'");
const notes223Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.23', '2026-12-20'");
const notes222Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.22', '2026-12-20'");
const notes221Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.21', '2026-12-20'");
const notes220Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.20', '2026-12-20'");
const notes219Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.19', '2026-12-19'");
const notes218Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.18', '2026-12-19'");
const notes217Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.17', '2026-12-19'");
const notes216Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.16', '2026-12-19'");
const notes215Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.15', '2026-12-19'");
const notes214Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.14', '2026-12-19'");
const previousNotes = page.indexOf("this.buildAppReleaseNotesEntry('2.1.13', '2026-12-19'");
const historyNotes = page.indexOf("this.buildAppReleaseNotesEntry('2.1.12', '2026-12-19'");
const projectNotes = page.indexOf("this.buildAppReleaseNotesEntry('2.1.11', '2026-12-01'");
const deepSeekLaunchNotes = page.indexOf("this.buildAppReleaseNotesEntry('2.1.10', '2026-12-01'");
const priorNotes = page.indexOf("this.buildAppReleaseNotesEntry('2.1.9', '2026-11-30'");
const olderNotes = page.indexOf("this.buildAppReleaseNotesEntry('2.1.8', '2026-11-28'");
assert(currentNotes >= 0 && projectNotes > currentNotes && deepSeekLaunchNotes > projectNotes &&
  priorNotes > deepSeekLaunchNotes && olderNotes > priorNotes,
  'show the current changelog before the previous releases');
assert(currentNotes < notes227Start && notes227Start < notes226Start && notes226Start < notes225Start && notes225Start < notes224Start && notes224Start < notes223Start && notes223Start < notes222Start &&
  notes222Start < notes221Start && notes221Start < notes220Start && notes220Start < notes219Start &&
  notes219Start < notes218Start && notes218Start < notes217Start &&
  notes217Start < notes216Start && notes216Start < notes215Start &&
  notes215Start < notes214Start && notes214Start < previousNotes &&
  previousNotes < historyNotes && historyNotes < projectNotes);
assert(currentNotes < notes230Start && notes230Start < notes229Start && notes229Start < notes228Start && notes228Start < notes227Start);
assert(currentNotes < notes231Start && notes231Start < notes230Start);
assert(currentNotes < notes232Start && notes232Start < notes231Start);
assert(currentNotes < notes233Start && notes233Start < notes232Start);
assert(currentNotes < notes234Start && notes234Start < notes233Start);
assert(currentNotes < notes235Start && notes235Start < notes234Start);
assert(currentNotes < notes236Start && notes236Start < notes235Start);
const notes238Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.38', '2026-12-22'");
const notes237Start = page.indexOf("this.buildAppReleaseNotesEntry('2.1.37', '2026-12-22'");
assert(currentNotes < notes238Start && notes238Start < notes237Start && notes237Start < notes236Start);
for (const key of ['窄屏', '下轮设置', '后台排队', '重复气泡']) {
  assert(page.slice(notes239Start, notes238Start).includes(key), key);
}
assert(page.slice(notes238Start, notes237Start).includes('桌面异步提问'));
const release237 = page.slice(notes237Start, notes236Start);
for (const key of ['移动数据', '公网', '前台', '建连', '认证', '按进度补读', '不重复提交']) {
  assert(release237.includes(key), key);
}
const release236 = page.slice(notes236Start, notes235Start);
for (const key of ['前台', '正文', '图片', '长任务', '首屏预览', '切换网络', '兼容旧版']) {
  assert(release236.includes(key), key);
}
const release235 = page.slice(notes235Start, notes234Start);
for (const key of ['原生队列', '模型', '思考等级', '速度', '后续轮次', '临时连接', '只读']) {
  assert(release235.includes(key), key);
}
const release234 = page.slice(notes234Start, notes233Start);
for (const key of ['完成提醒', '最终回复', '流式草稿', '历史翻页', '队列回执', '不重复发送']) {
  assert(release234.includes(key), key);
}
const release233 = page.slice(notes233Start, notes232Start);
for (const key of ['轮次', '完成提醒', '流式回复', '命令结果', '历史翻页', '本地预览']) {
  assert(release233.includes(key), key);
}
const release232 = page.slice(notes232Start, notes231Start);
for (const key of ['发送编号', '待确认指令', '流式回复', '历史翻页', '本地预览', '可视化文件', '附件', '缓存']) {
  assert(release232.includes(key), key);
}
const current = page.slice(notes231Start, notes230Start);
for (const key of ['待确认指令', '发送失败', '附件预览', '缩略图', '消息错序', '流式回复', '历史索引']) {
  assert(current.includes(key), key);
}
const notes230 = page.slice(notes230Start, notes229Start);
assert(notes230.includes('图片草稿') && notes230.includes('预上传') && notes230.includes('未重复发送') &&
  notes230.includes('项目排序') && notes230.includes('局域网') &&
  notes230.includes('公网认证') && notes230.includes('解除配对') && notes230.includes('网关确认'));
const notes229 = page.slice(notes229Start, notes228Start);
assert(notes229.includes('任务列表') && notes229.includes('电脑离线') && notes229.includes('待确认指令') &&
  notes229.includes('归档同步') && notes229.includes('自动刷新') &&
  notes229.includes('订阅额度') && notes229.includes('分批补发'));
const notes228 = page.slice(notes228Start, notes227Start);
assert(notes228.includes('选中的电脑') && notes228.includes('取消排队') && notes228.includes('不自动重发') &&
  notes228.includes('切回局域网') && notes228.includes('拒绝过期操作') &&
  notes228.includes('桌面提问') && notes228.includes('审批确认') &&
  notes228.includes('DeepSeek') && notes228.includes('历史记录') && notes228.includes('流式更新'));
const notes227 = page.slice(notes227Start, notes226Start);
assert(notes227.includes('首屏') && notes227.includes('取消排队') && notes227.includes('不自动重发') &&
  notes227.includes('取消图片上传') && notes227.includes('公网读取') &&
  notes227.includes('审批状态') && notes227.includes('DeepSeek') && notes227.includes('阅读位置'));
const notes226 = page.slice(notes226Start, notes225Start);
assert(notes226.includes('长对话') && notes226.includes('模型和权限') && notes226.includes('误确认') &&
  notes226.includes('误取消或引导') && notes226.includes('回执未知') &&
  notes226.includes('重复缓存') && notes226.includes('保存中断'));
const notes225 = page.slice(notes225Start, notes224Start);
assert(notes225.includes('首屏') && notes225.includes('补读缺失片段') && notes225.includes('图片、链接') &&
  notes225.includes('缩略图') && notes225.includes('已完成的回复'));
const notes224 = page.slice(notes224Start, notes223Start);
assert(notes224.includes('历史翻页') && notes224.includes('断点继续') && notes224.includes('误报未读') && notes224.includes('长对话'));
const notes223 = page.slice(notes223Start, notes222Start);
assert(notes223.includes('任务列表') && notes223.includes('编辑草稿') && notes223.includes('未读消息') && notes223.includes('断线补读'));
const notes222 = page.slice(notes222Start, notes221Start);
assert(notes222.includes('流式回复') && notes222.includes('附件分批') && notes222.includes('进行中') && notes222.includes('换图'));
const notes221 = page.slice(notes221Start, notes220Start);
assert(notes221.includes('键盘') && notes221.includes('历史翻页') && notes221.includes('重连补发') && notes221.includes('逐段显示'));
const notes220 = page.slice(notes220Start, notes219Start);
assert(notes220.includes('流式回复') && notes220.includes('跨页') && notes220.includes('阅读位置'));
const notes219 = page.slice(notes219Start, notes218Start);
assert(notes219.includes('完整题干') && notes219.includes('桌面提问') && notes219.includes('不自动重发答案'));
const notes218 = page.slice(notes218Start, notes217Start);
assert(notes218.includes('实时消息已补齐') && notes218.includes('补发的消息顺序'));
assert(notes218.includes('手动刷新') && notes218.includes('历史翻页'));
const notes217 = page.slice(notes217Start, notes216Start);
assert(notes217.includes('快速切换任务') && notes217.includes('回到最新') && notes217.includes('历史补读'));
assert(notes217.includes('直连读取') && notes217.includes('有目标的任务'));
const notes216 = page.slice(notes216Start, notes215Start);
assert(notes216.includes('公网排队') && notes216.includes('限流重试') && notes216.includes('关闭附件'));
assert(notes216.includes('DeepSeek 切换会话') && notes216.includes('只核对不重发'));
const notes215 = page.slice(notes215Start, notes214Start);
assert(notes215.includes('任务列表超时') && notes215.includes('已归档任务') && notes215.includes('双栏对话'));
assert(notes215.includes('DeepSeek 重连') && notes215.includes('语音输入页') && notes215.includes('防止重复发送'));
const notes214 = page.slice(notes214Start, previousNotes);
assert(notes214.includes('文字和图片草稿') && notes214.includes('回执迟到'));
assert(notes214.includes('重试补读') && notes214.includes('不重发指令'));
const notes213 = page.slice(previousNotes, historyNotes);
assert(notes213.includes('长对话补读') && notes213.includes('页内缺口'));
assert(notes213.includes('切换任务') && notes213.includes('保留未读状态'));
const latest = page.slice(historyNotes, projectNotes);
assert(latest.includes('执行记录按顺序穿插在正文中'));
assert(latest.includes('缩略图按需加载'));
assert(latest.includes('回到最新消息'));
assert(latest.includes('历史记录被误算为未读'));
assert(latest.includes('流式回复'));
const projects = page.slice(projectNotes, deepSeekLaunchNotes);
assert(projects.includes('Codex 项目列表支持一键收起'));
assert(projects.includes('最近任务、进入聊天和搜索'));
assert(projects.includes('「下次使用」和「上次使用」'));
assert(projects.includes('模型切换仍在电脑端'));
const deepSeekLaunch = page.slice(deepSeekLaunchNotes, priorNotes);
assert(deepSeekLaunch.includes('与 Codex 并列的 DeepSeek Harness 入口'));
assert(deepSeekLaunch.includes('流式回复，发送去重'));
const previous = page.slice(priorNotes, olderNotes);
assert(previous.includes('首条气泡和首段回复'));
assert(previous.includes('停留 2.8 秒，再逐帧向上收合'));
assert(previous.includes('减少聊天内容闪跳'));
assert(page.includes('新推送的消息以「微弹入」显示'));
assert(page.includes('任务详情支持打开网页、下载文件和保存图片'));
assert(page.includes('局域网优先、公网中继兜底'));

console.log(`PASS: app version ${versionName} (${versionCode}) and expandable release notes`);
