const MAX_FRAGMENT_CHARS: number = 1_000_000;
const FRAME_POLICY: string = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
  "img-src data: blob:; font-src data:; media-src data: blob:; connect-src 'none'; " +
  "frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; worker-src 'none'";
// Codex renders multi-variant fragments with host-provided navigation. Keep the
// selection entirely inside the isolated frame; no native bridge is exposed.
const CAROUSEL_RUNTIME: string = `(()=>{
  for(const root of document.querySelectorAll('.viz-carousel')){
    const panels=Array.from(root.children).filter(item=>item.hasAttribute('data-variant'));
    if(panels.length<2)continue;
    let active=panels.findIndex(panel=>!panel.hidden);
    if(active<0)active=0;
    const controls=document.createElement('div');
    controls.className='starly-viz-controls';
    controls.setAttribute('role','group');
    controls.setAttribute('aria-label','预览版本切换');
    const previous=document.createElement('button');
    previous.type='button';previous.className='starly-viz-previous';
    previous.textContent=(root.dataset.previousLabel||'上一版').slice(0,60);
    const caption=document.createElement('span');
    caption.className='starly-viz-caption';caption.setAttribute('aria-live','polite');
    const next=document.createElement('button');
    next.type='button';next.className='starly-viz-next';
    next.textContent=(root.dataset.nextLabel||'下一版').slice(0,60);
    controls.append(previous,caption,next);root.insertBefore(controls,root.firstChild);
    function select(index){
      active=Math.max(0,Math.min(index,panels.length-1));
      panels.forEach((panel,i)=>{panel.hidden=i!==active;});
      const label=(panels[active].dataset.variant||('版本 '+(active+1))).slice(0,100);
      root.dataset.activeVariant=label;
      caption.textContent=(active+1)+' / '+panels.length+'  '+label;
      previous.disabled=active===0;next.disabled=active===panels.length-1;
    }
    previous.addEventListener('click',()=>select(active-1));
    next.addEventListener('click',()=>select(active+1));
    select(active);
  }
})();`;

// The fragment runs in an opaque-origin sandboxed iframe, never in the native
// host page. The Web component separately blocks network, files and permissions.
export function makeCodexVisualizationDocument(fragment: string, iconRuntime: string): string {
  if (fragment.length === 0 || fragment.length > MAX_FRAGMENT_CHARS || fragment.includes('\u0000')) {
    throw new Error('可视化内容为空或超过预览上限');
  }
  const safeIcons = iconRuntime.replace(/<\/script/gi, '<\\/script');
  return '<!doctype html><html><head><meta charset="utf-8">' +
    '<meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<meta name="referrer" content="no-referrer">' +
    `<meta http-equiv="Content-Security-Policy" content="${FRAME_POLICY}">` +
    '<style>:root{--background:#fff;--foreground:#202124;--muted:#f2f4f7;' +
    '--muted-foreground:#667085;--primary:#175cd3;--primary-foreground:#fff;' +
    '--card:#fff;--card-foreground:#202124;--border:#e4e7ec;--font-size-base:14px}' +
    'html,body{margin:0;padding:0;min-height:100%;font-family:system-ui,sans-serif}' +
    '.viz-dotted-background{background-image:radial-gradient(circle,#20212424 .8px,transparent .8px);' +
    'background-position:center;background-size:16px 16px}' +
    '.viz-carousel>[data-variant][hidden]{display:none!important}' +
    '.viz-carousel>.starly-viz-controls{position:sticky;top:0;z-index:2147483000;display:flex;' +
    'align-items:center;justify-content:center;gap:8px;padding:8px;background:#fffffff2;' +
    'border-bottom:1px solid #e4e7ec;backdrop-filter:blur(10px)}' +
    '.viz-carousel>.starly-viz-controls button{min-height:40px;padding:7px 12px;border:1px solid #d0d5dd;' +
    'border-radius:10px;background:#fff;color:#175cd3;font:600 13px system-ui,sans-serif;' +
    'white-space:nowrap;touch-action:manipulation}' +
    '.viz-carousel>.starly-viz-controls button:disabled{opacity:.4}' +
    '.viz-carousel>.starly-viz-controls .starly-viz-caption{min-width:0;max-width:50%;overflow:hidden;' +
    'text-overflow:ellipsis;white-space:nowrap;text-align:center;color:#344054;font:600 13px system-ui,sans-serif}' +
    '</style><script>' + safeIcons + '</script></head><body>' + fragment +
    '<script>' + CAROUSEL_RUNTIME + '</script>' +
    '<script>try{globalThis.lucide?.createIcons({attrs:{width:16,height:16}})}catch(_error){}</script>' +
    '</body></html>';
}
