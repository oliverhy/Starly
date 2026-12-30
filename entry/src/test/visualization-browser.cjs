// Optional browser integration test. Pass an existing local Codex visualization
// as argv[2]; it is read only. No external requests are allowed during the run.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const { pathToFileURL } = require('url');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const playwright = require(path.join(process.env.USERPROFILE, '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));
const main = path.resolve(__dirname, '../main');
const fragmentPath = process.argv[2] || path.join(__dirname,'fixtures/visualization.html');
const fragment = fs.readFileSync(fragmentPath, 'utf8');
const source = fs.readFileSync(path.join(main, 'ets/model/CodexVisualization.ets'), 'utf8');
const context = { exports: {} };
vm.createContext(context);
vm.runInContext(ts.transpileModule(source, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText, context);
const icons = fs.readFileSync(path.join(main, 'resources/rawfile/visualization-lucide.min.js'), 'utf8');
const host = pathToFileURL(path.join(main, 'resources/rawfile/starly-visualization-host.html')).href;
const executablePath = process.env.STARLY_TEST_BROWSER || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';

(async () => {
  const browser = await playwright.chromium.launch({ executablePath, headless: true });
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1 });
  const network = [];
  await page.route(/^https?:/, async route => { network.push(route.request().url()); await route.abort(); });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(host);
    const doc = context.exports.makeCodexVisualizationDocument(fragment, icons);
    assert.equal(await page.evaluate(documentText => window.StarlyVisualization.load(documentText), doc), true);
    const viewer = page.frameLocator('#preview');
    await viewer.locator('.sl-device').waitFor({ state: 'visible', timeout: 10000 });
    assert((await viewer.locator('svg.lucide').count()) > 0, 'bundled icon runtime rendered');
    const screenshot = process.env.STARLY_VISUALIZATION_SCREENSHOT;
    if (screenshot) await page.screenshot({ path: screenshot });
    await viewer.locator('[data-tab=stats]').click();
    assert.equal(await viewer.locator('.sl-device').getAttribute('data-page'), 'stats');
    await viewer.locator('[data-tab=ai]').click();
    assert.equal(await viewer.locator('.sl-device').getAttribute('data-page'), 'ai');
    const iframe = page.frames().find(frame => frame !== page.mainFrame());
    assert(iframe, 'sandbox frame exists');
    const isolated = await iframe.evaluate(async () => {
      let parentDenied = false;
      try { void parent.document.body; } catch (_) { parentDenied = true; }
      let fetchDenied = false;
      try { await fetch('https://example.invalid/starly-test'); } catch (_) { fetchDenied = true; }
      return { parentDenied, fetchDenied };
    });
    assert.equal(isolated.parentDenied, true, 'opaque origin denies parent DOM');
    assert.equal(isolated.fetchDenied, true, 'CSP denies external fetch');
    assert.equal(network.length, 0, 'no external network request escaped CSP');
    assert.deepEqual(errors, []);
    console.log('visualization browser: display, interaction, icons, and sandbox passed');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
