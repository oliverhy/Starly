(p => {
  const visible = e => !!e && e.getClientRects().length > 0;
  const clean = s => String(s || '').replace(/\r\n/g, '\n').replace(/\u00a0/g, ' ').trim();
  const norm = s => String(s || '').toLowerCase().replace(/[^a-z0-9]/g, '').replace(/^gpt/, '');
  const fail = (code) => ({ok:false, code});
  const roots = [...document.querySelectorAll('[data-codex-composer-root]')].filter(visible);
  if (roots.length !== 1) return fail('composer');
  const root = roots[0];
  const markers = [...root.querySelectorAll('[data-above-composer-conversation-id]')];
  const ids = [...new Set(markers.map(e => e.getAttribute('data-above-composer-conversation-id')).filter(Boolean))];
  if (ids.length !== 1 || ids[0] !== p.threadId)
    return fail('thread');
  const editors = [...root.querySelectorAll('[contenteditable="true"][role="textbox"]')].filter(visible);
  if (editors.length !== 1) return fail('composer');
  const editor = editors[0];
  const attachments = () => {
    const nodes = [...root.querySelectorAll(
    '[data-testid*="attachment" i], [data-testid*="image-preview" i], [data-testid*="file-preview" i], [data-attachment], [data-attachment-id], img[src^="blob:"], img[src^="data:"], input[type="file"]')]
      .filter(e => e.tagName === 'INPUT' ? !!e.files && e.files.length > 0 : visible(e));
    // Preview wrappers and their nested thumbnails describe the same files.
    const previews = nodes.filter(e => e.tagName !== 'INPUT');
    return previews.length ? previews.filter(e => !previews.some(other => e !== other && e.contains(other))).length :
      nodes.reduce((n, input) => n + input.files.length, 0);
  };
  const draft = () => clean(editor.innerText || editor.textContent);
  // A whitespace-only draft is still a user's draft. Empty editor markup such
  // as <p><br></p> has no textContent and remains usable.
  const hasDraft = () => (editor.textContent || '').length > 0 ||
    editor.querySelectorAll('p').length > 1 || !!editor.querySelector('img, video, canvas, [data-attachment]');
  if (p.action === 'confirmed') return {ok: !hasDraft() && attachments() === 0};
  const busy = [...root.querySelectorAll('button')].some(e => visible(e) &&
    /stop|cancel generation|停止|中止/i.test((e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '')));
  if (busy) return fail('busy');
  if ([...document.querySelectorAll('[role="dialog"]')].some(visible)) return fail('dialog');
  const setting = root.querySelector('[data-composer-navigation-target="reasoning"]');
  const label = clean(setting?.textContent).replace(/\s*(?:极高|最高|超高|高|中|低|X-High|High|Medium|Light|Low)\s*$/i, '');
  if (p.model && (!label || norm(label) !== norm(p.model))) return fail('model');
  const effort = setting?.getAttribute('data-selected-reasoning-effort') || '';
  if (p.effort && effort !== p.effort) return fail('effort');
  const permission = root.querySelector('[data-composer-navigation-target="permissions"]');
  const permissionText = clean(permission?.textContent) + ' ' + (permission?.getAttribute('aria-label') || '');
  const permissions = {
    default: /默认|请求批准|请求审批|ask for approval|default/i,
    autoApprove: /替我审批|替我批准|自动审批|自动审核|approve for me|auto.?review/i,
    readOnly: /只读|read.?only/i,
    fullAccess: /完全访问|完整访问|完整存取|full.?access/i
  };
  if (p.permission && (!permissions[p.permission] || !permissions[p.permission].test(permissionText)))
    return fail('permission');
  if (p.tier && p.tier !== 'default') {
    const tier = setting?.getAttribute('data-selected-service-tier') || '';
    if (tier !== p.tier) return fail('tier');
  }
  if (p.action === 'preflight') {
    if (hasDraft() || attachments()) return fail('draft');
    return {ok:true};
  }
  if (p.action === 'stage') {
    if (hasDraft() || attachments()) return fail('draft');
    editor.focus();
    if (p.text && !document.execCommand('insertText', false, p.text)) return fail('staged');
    if (draft() !== clean(p.text)) return fail('staged');
    if (p.imageData) {
      const transfer = new DataTransfer();
      const images = Array.isArray(p.imageData) ? p.imageData : [p.imageData];
      for (const [index, url] of images.entries()) {
        const match = /^data:(image\/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/=]+)$/.exec(url);
        if (!match) return fail('staged');
        const binary = atob(match[2]);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
        transfer.items.add(new File([bytes], 'starly-' + (index + 1) + '.' + match[1].split('/')[1], {type: match[1]}));
      }
      const event = new ClipboardEvent('paste', {bubbles:true, cancelable:true, clipboardData:transfer});
      editor.dispatchEvent(event);
      if (!event.defaultPrevented) return fail('staged');
    }
    return {ok:true};
  }
  if (p.action === 'ready' || p.action === 'submit') {
    if (draft() !== clean(p.text)) return fail('changed');
    const count = attachments();
    if (p.hasImage && count !== (p.imageCount || 1)) return fail('image');
    if (!p.hasImage && count !== 0) return fail('changed');
    if (p.action === 'ready') return {ok:true};
    let buttons = [...root.querySelectorAll('button')].filter(e => visible(e) &&
      /send|发送/i.test((e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '')));
    if (buttons.length === 0) buttons = [...root.querySelectorAll('.composer-surface-chrome button.size-token-button-composer')].filter(visible);
    if (buttons.length !== 1 || buttons[0].disabled || buttons[0].getAttribute('aria-disabled') === 'true') return fail('send');
    buttons[0].click();
    return {ok:true};
  }
  return fail('composer');
})
