// Tests Starly's isolated carousel host with a local visualization fragment.
// Pass the path to a multi-variant Codex visualization as argv[2].
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const { pathToFileURL } = require('url');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const { chromium } = require(path.join(process.env.USERPROFILE,
  '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));
const main = path.resolve(__dirname, '../main');
const fragmentPath = process.argv[2] || path.join(__dirname,'fixtures/visualization.html');
const context = { exports: {} };
vm.createContext(context);
const model = fs.readFileSync(path.join(main, 'ets/model/CodexVisualization.ets'), 'utf8');
vm.runInContext(ts.transpileModule(model, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText, context);
const fragment = fs.readFileSync(fragmentPath, 'utf8');
const icons = fs.readFileSync(path.join(main, 'resources/rawfile/visualization-lucide.min.js'), 'utf8');
const host = pathToFileURL(path.join(main, 'resources/rawfile/starly-visualization-host.html')).href;

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.STARLY_TEST_BROWSER ||
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', headless: true });
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  const external = [];
  await page.route(/^https?:/, async route => { external.push(route.request().url()); await route.abort(); });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  try {
    await page.goto(host);
    const documentText = context.exports.makeCodexVisualizationDocument(fragment, icons);
    assert.equal(await page.evaluate(text => window.StarlyVisualization.load(text), documentText), true);
    const frame = page.frameLocator('#preview');
    const carousel = frame.locator('.viz-carousel').first();
    const first = carousel.locator(':scope > [data-variant]').nth(0);
    const second = carousel.locator(':scope > [data-variant]').nth(1);
    await first.waitFor({ state: 'visible', timeout: 15000 });
    assert.equal(await second.isVisible(), false);
    const next = carousel.locator('.starly-viz-next');
    const previous = carousel.locator('.starly-viz-previous');
    assert(await next.isVisible(), 'the mobile preview must provide a next-variant control');
    assert.equal(await previous.isDisabled(), true);
    await next.click();
    assert.equal(await first.isVisible(), false);
    assert.equal(await second.isVisible(), true);
    assert.match(await carousel.locator('.starly-viz-caption').innerText(), /2\s*\/\s*2.*原型二/);
    assert.equal(await next.isDisabled(), true);
    assert.equal(await carousel.getAttribute('data-active-variant'), '原型二');
    const motion = second.locator('[data-motion]');
    assert.equal(await motion.getAttribute('aria-pressed'), 'false');
    await motion.click();
    assert.equal(await motion.getAttribute('aria-pressed'), 'true', 'prototype two remains interactive');
    const screenshot = process.env.STARLY_VISUALIZATION_SCREENSHOT;
    if (screenshot) await page.screenshot({ path: screenshot });
    await previous.click();
    assert.equal(await first.isVisible(), true);
    assert.equal(await second.isVisible(), false);
    const synthetic = '<div class="viz-carousel" aria-label="多版本">' +
      '<section data-variant="甲&lt;img&gt;">a</section>' +
      '<section data-variant="乙" hidden>b</section><section data-variant="丙" hidden>c</section></div>' +
      '<div class="viz-carousel"><section data-variant="独立一">x</section>' +
      '<section data-variant="独立二" hidden>y</section></div>' +
      '<div class="viz-carousel"><section data-variant="唯一">only</section></div>';
    const syntheticDoc = context.exports.makeCodexVisualizationDocument(synthetic, icons);
    assert.equal(await page.evaluate(text => window.StarlyVisualization.load(text), syntheticDoc), true);
    const groups = frame.locator('.viz-carousel');
    await groups.nth(0).locator('.starly-viz-next').waitFor();
    assert.match(await groups.nth(0).locator('.starly-viz-caption').innerText(), /1\s*\/\s*3.*甲<img>/);
    assert.equal(await groups.nth(0).locator('.starly-viz-caption img').count(), 0, 'labels are text, not HTML');
    assert.equal(await groups.nth(2).locator('.starly-viz-controls').count(), 0, 'single variant has no switcher');
    await groups.nth(0).locator('.starly-viz-next').click();
    await groups.nth(0).locator('.starly-viz-next').click();
    assert.equal(await groups.nth(0).getAttribute('data-active-variant'), '丙');
    assert.equal(await groups.nth(1).getAttribute('data-active-variant'), '独立一');
    await groups.nth(1).locator('.starly-viz-next').click();
    assert.equal(await groups.nth(1).getAttribute('data-active-variant'), '独立二');
    assert.equal(external.length, 0, 'preview did not access external network');
    assert.deepEqual(errors, []);
    console.log('visualization carousel: both variants and prototype interaction passed');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
