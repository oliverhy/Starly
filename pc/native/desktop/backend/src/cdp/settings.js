(p => {
  const roots = [...document.querySelectorAll('[data-codex-composer-root]')]
    .filter(e => e.getClientRects().length > 0);
  if (roots.length !== 1) return null;
  const root = roots[0];
  const ids = [...new Set([...root.querySelectorAll('[data-above-composer-conversation-id]')]
    .map(e => e.getAttribute('data-above-composer-conversation-id')).filter(Boolean))];
  if (ids.length !== 1 || ids[0] !== p.threadId) return null;
  const setting = root.querySelector('[data-composer-navigation-target="reasoning"]');
  if (!setting) return null;
  const model = setting.getAttribute('data-selected-model') ||
    (setting.textContent || '').trim().replace(/\s*(?:极高|最高|超高|高|中|低|X-High|High|Medium|Light|Low)\s*$/i, '');
  const effort = setting.getAttribute('data-selected-reasoning-effort') || '';
  const tier = setting.getAttribute('data-selected-service-tier');
  return { model: model.slice(0,96), effort: effort.slice(0,32),
           ...(tier ? {serviceTier: tier.slice(0,32)} : {}) };
})
