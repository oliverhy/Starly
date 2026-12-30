(p => {
  const roots = [...document.querySelectorAll('[data-codex-composer-root]')].filter(e => e.getClientRects().length > 0);
  if (roots.length !== 1) return null;
  const markers = [...roots[0].querySelectorAll('[data-above-composer-conversation-id]')];
  const ids = [...new Set(markers.map(e => e.getAttribute('data-above-composer-conversation-id')).filter(Boolean))];
  if (ids.length !== 1 || ids[0] !== p.threadId) return null;
  const running = [...roots[0].querySelectorAll('button')].some(e => e.getClientRects().length > 0 &&
    /stop|cancel generation|停止|中止/i.test((e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '')));
  if (!running) return null;
  const nodes = [...document.querySelectorAll('[data-content-search-unit-key]')].filter(e => e.getClientRects().length > 0);
  for (let i = nodes.length - 1; i >= 0; i--) {
    const node = nodes[i];
    const role = node.closest('[data-message-author-role], [data-message-role], [data-role]') ||
      node.querySelector('[data-message-author-role], [data-message-role], [data-role]');
    const identity = [node.getAttribute('data-content-search-unit-key'), role?.getAttribute('data-message-author-role'),
      role?.getAttribute('data-message-role'), role?.getAttribute('data-role'), role?.getAttribute('aria-label')].filter(Boolean).join(' ');
    if (/(?:^|[-_: ])(?:user|you)(?:$|[-_: ])/i.test(identity)) return null;
    if (!/(?:^|[-_: ])(?:assistant|codex)(?:$|[-_: ])/i.test(identity)) continue;
    const markdown = node.matches('[class*="markdown"]') ? node : node.querySelector('[class*="markdown"]');
    const text = (markdown?.innerText || '').trim();
    if (text) return text.slice(0, 100000);
  }
  return null;
})
