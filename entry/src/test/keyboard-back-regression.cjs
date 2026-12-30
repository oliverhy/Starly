// Exercise the real page and modal back handlers without an emulator.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.join(__dirname, '../main/ets/pages/Index.ets'), 'utf8');
function method(prefix) {
  const start = source.indexOf(`  ${prefix}(`);
  assert(start >= 0, prefix);
  const end = source.indexOf('\n  private ', start + 1);
  assert(end > start, prefix);
  return source.slice(start, end);
}
let hides = 0;
const context = {
  DismissReason: { PRESS_BACK: 0 },
  inputMethod: { getController: () => ({ hideTextInput: () => { hides++; return Promise.resolve(); } }) }
};
const code = `class Harness {${method('onBackPress')}\n${method('private dismissKeyboardForBack')}\n${method('private handleCodexConversationDismiss')}}; this.Harness=Harness;`;
vm.createContext(context);
vm.runInContext(ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText, context);
const h = new context.Harness();
let closed = 0;
let dismissed = 0;
Object.assign(h, { keyboardInset: 400, lastKeyboardHiddenAt: 0, keyboardDismissRequested: false,
  codexChatViewerKind: '', closeCodexChatViewer() { this.codexChatViewerKind = ''; },
  animateCodexFold(change) { change(); },
  codexGoalEditing: false, codexQueueMenuId: '', codexTaskRenameMode: false, codexTaskMenuId: '',
  approvalId: '', isPairingOverlayMounted: false, codexSettingsMenu: '', codexFullAccessConfirm: false,
  isCodexConversationOpen: true, selectedCodexProject: 'project',
  closeRemoteCodexConversation() { closed++; this.isCodexConversationOpen = false; } });
const back = { reason: 0, dismiss: () => { dismissed++; } };
h.handleCodexConversationDismiss(back);
assert.equal(hides, 1);
assert.equal(closed, 0);
assert.equal(dismissed, 0);
assert.equal(h.isCodexConversationOpen, true);
// Once the keyboard has hidden, a second back closes the conversation.
h.keyboardInset = 0;
h.keyboardDismissRequested = false;
h.handleCodexConversationDismiss(back);
assert.equal(closed, 1);
assert.equal(dismissed, 1);
// Some devices deliver keyboardHeightChange(0) before the back callback.
h.isCodexConversationOpen = true;
h.lastKeyboardHiddenAt = Date.now();
h.handleCodexConversationDismiss(back);
assert.equal(closed, 1);
assert.equal(dismissed, 1);
assert.equal(h.lastKeyboardHiddenAt, 0);
// An in-conversation editor also consumes back without closing the cover.
h.codexGoalEditing = true;
h.handleCodexConversationDismiss(back);
assert.equal(h.codexGoalEditing, false);
assert.equal(h.isCodexConversationOpen, true);
h.codexChatViewerKind = 'gallery';
h.handleCodexConversationDismiss(back);
assert.equal(h.codexChatViewerKind, '');
assert.equal(h.isCodexConversationOpen, true, 'back closes the active preview before the conversation');
assert(source.includes('this.handleCodexConversationDismiss(action)'));
console.log('PASS: modal back hides keyboard first, handles event ordering and preserves inner editors');
