'use strict';
// Only transform copies. A changed anchor in a production file must stop the build.
module.exports = function instrument({read, save, entry, fullList = false}) {
  const ets = entry+'ets/';
  const snippet = name => read('lab/bridge-usb/'+name+'.ets.in');
  const replace = (s,k,v) => {
    if (!s.includes(k) || s.indexOf(k)!==s.lastIndexOf(k)) throw Error('missing/ambiguous anchor: '+k);
    return s.replace(k,()=>v);
  };
  save(ets+'entryability/EntryAbility.ets',snippet('LabAbility'));
  save(ets+'pages/LabIdle.ets',snippet('LabIdle'));
  save(ets+'service/UsbMeter.ets',snippet('UsbMeter'));
  save(entry+'resources/base/profile/main_pages.json',JSON.stringify({src:['pages/Index','pages/LabIdle']}));
  const prefix = "import usb from '../service/UsbMeter';\n";
  let index = prefix+read(ets+'pages/Index.ets');
  index = replace(index,'    this.initializePage();','    this.usbStart();');
  index = replace(index,'      rows = edge.rows;',
    "      rows = edge.rows;\n      usb.mark(edge.atHead ? 'edge-head' : 'edge-tail', rows.length);");
  const labPage = snippet('LabPage');
  // The measured default is the shipping reader. Only the control build
  // should change its initialization; never opt the Lab in separately.
  if (fullList) {
    index = replace(index,'  private codexTimelineEdges?: CodexTimelineEdges = new CodexTimelineEdges();',
      '  private codexTimelineEdges?: CodexTimelineEdges;');
  }
  index = replace(index,'  aboutToAppear(): void {',labPage+'\n  aboutToAppear(): void {');
  index = replace(index,'          this.selectCodexTask(nextThreadId);',
    '          if (nextThreadId === usb.thread) usb.onList();');
  index = replace(index,'        this.applyCodexThreadDetail(detail, requestId);',
    '        this.applyCodexThreadDetail(detail, requestId);\n'+
    '        if (requestId) usb.applied(requestId);');
  for (const [anchor, label] of [
    ['    if (!this.codexChatJumping || !this.isCodexChatAtLatest()) return false;', 'landed'],
    ['      // Retry against the real edge after the latest data has completed layout.', 'retry-edge'],
    ['    const plan = this.planOlderCodexMessages(batch);', 'plan'],
    ['    const nativeRows = this.transcriptKernel?.insert(currentRows, plan, before);', 'insert'],
    ['    this.prependOlderCodexMessages(batch, detail.hasMoreBefore, plan);', 'prepend']
  ]) index = replace(index,anchor,anchor+"\n    usb.mark('"+label+"', this.usbPage);");
  index = replace(index,'                this.onCodexMessageArrivalVisibility(row, visible && ratio >= 0.06);',
    "                if (visible && ratio >= 0.06 && row.kind === 'message' && row.items.length &&\n"+
    "                  row.items[0].role !== 'activity') usb.visible(row.items[0].id);\n"+
    '                this.onCodexMessageArrivalVisibility(row, visible && ratio >= 0.06);');
  index = replace(index,'      const computers = await pairingDiscoveryService.discover();',
    '      const computers: DiscoveredComputer[] = [];');
  for (const flag of ['false','true']) {
    index = replace(index,'if (live) this.notifyCodexTurn(threadId, eventId, '+flag+');',
      "if (live) usb.mark('turn-event');");
  }
  // Disable navigation and all editing; gestures and commands during a lab
  // session are driven solely by the finite set of test controls.
  index = replace(index,"    .bindContentCover($$this.isCodexConversationOpen,",
    "    .hitTestBehavior(HitTestMode.Block)\n    .bindContentCover($$this.isCodexConversationOpen,");
  save(ets+'pages/Index.ets',index);
  let remote = "import usb from './UsbMeter';\n"+read(ets+'service/RemoteInputClient.ets');
  remote = replace(remote,'    const socket = webSocket.createWebSocket();',
    '    if (!usb.accepts(config, transport)) return false;\n    const socket = webSocket.createWebSocket();');
  // This flag also gates the initial switchTransport, not just retries.
  remote = replace(remote,'    if (!this.shouldReconnect || this.currentConfig === null || this.reconnectTimer >= 0) {',
    '    if (this.currentConfig?.host === "127.0.0.1" || !this.shouldReconnect || this.currentConfig === null || this.reconnectTimer >= 0) {');
  remote = replace(remote,'    this.ensureNetworkWatcher();','');
  remote = replace(remote,'    this.notifyNetworkChanged();\n    return await result;','    return await result;');
  remote = replace(remote,"    const operation = String(request['type'] ?? '');",
    "    const operation = String(request['type'] ?? '');\n"+
    "    if (!['codex_snapshot_request','codex_thread_request','codex_watch','ping'].includes(operation)) return false;\n"+
    "    if (request['threadId'] && request['threadId'] !== usb.thread) return false;\n"+
    "    if (operation === 'codex_thread_request') usb.reading(requestId, String(request['beforeMessageId'] ?? ''));");
  remote = replace(remote,"      const message = JSON.parse(raw) as Record<string, Object>;",
    "      const message = JSON.parse(raw) as Record<string, Object>;\n      usb.packet(message);");
  save(ets+'service/RemoteInputClient.ets',remote);
  let markdown = prefix+read(ets+'component/CodexMarkdownView.ets');
  for (const rhs of ['this.streamRenderer.render(this.source)','layout.blocks']) {
    const anchor='this.blocks = '+rhs+';';
    markdown=replace(markdown,anchor+'\n',anchor+'\n    usb.block(this.source);\n');
  }
  save(ets+'component/CodexMarkdownView.ets',markdown);
};
