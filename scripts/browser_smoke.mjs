import assert from "node:assert/strict";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [demoPath, halfSwitchPath, sevenRegimesPath] = process.argv.slice(2);
if (!demoPath) {
  throw new Error("Usage: node scripts/browser_smoke.mjs DEMO_REPORT [HALF_SWITCH_REPORT [SEVEN_REGIMES_REPORT]]");
}
// The optional precision fixture has two consecutive 1 ms targeted jobs
// in parallel with one 1 ms fixed job.
const modulePath = process.env.PLAYWRIGHT_MODULE;
const { chromium } = await import(modulePath ? pathToFileURL(resolve(modulePath)).href : "playwright");
const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL || undefined });
const errors = [];
const requests = [];

async function openReport(reportPath, viewport) {
  const page = await browser.newPage({ viewport, offline: true });
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("request", (request) => requests.push(request.url()));
  await page.addInitScript(() => {
    const fillText = CanvasRenderingContext2D.prototype.fillText;
    window.axisLabels = new Set();
    CanvasRenderingContext2D.prototype.fillText = function (text, ...args) {
      if (this.textAlign === "right") window.axisLabels.add(text);
      return fillText.call(this, text, ...args);
    };
  });
  await page.goto(pathToFileURL(resolve(reportPath)).href);
  await page.locator("#factor:enabled").waitFor();
  return page;
}

try {
  const demo = await openReport(demoPath, { width: 1280, height: 960 });
  assert.equal(await demo.locator("#current").textContent(), "228 s");
  assert.match(await demo.locator("#savings").textContent(), /122 s saved/);
  const slider = demo.locator("#factor");
  await slider.focus();
  await slider.press("ArrowLeft");
  assert.notEqual(await slider.inputValue(), "500");
  assert.notEqual(await demo.locator("#current").textContent(), "228 s");
  await demo.locator('button[data-point="1/5"]').click();
  assert.equal(await demo.locator("#current").textContent(), "200 s");
  assert.match(await demo.locator("#boundary").textContent(), /Path switch at 1\/5\. Regimes 3 and 4 tie/);
  await demo.locator('button[data-segment="3"]').click();
  assert.match(await demo.locator("#path-count").textContent(), /^Regime 4 ·/);
  assert.equal(await demo.locator("#boundary").isVisible(), false);
  await demo.close();

  const mobile = await openReport(demoPath, { width: 390, height: 844 });
  const fits = await mobile.evaluate(() => document.documentElement.scrollWidth === innerWidth);
  assert.equal(fits, true, "The report must fit the mobile viewport");
  await mobile.close();

  if (halfSwitchPath) {
    const half = await openReport(halfSwitchPath, { width: 1000, height: 860 });
    const preset = half.locator('button[data-point="1/2"]');
    assert.equal(await preset.count(), 1);
    assert.match(await preset.textContent(), /2× · switch 1\/2/);
    await preset.click();
    assert.match(await half.locator("#boundary").textContent(), /Regimes 1 and 2 tie/);
    assert.deepEqual(await half.locator("#path strong").allTextContents(), ["1/2 ms", "1/2 ms"]);
    assert.deepEqual(await half.evaluate(() => Array.from(window.axisLabels)),
      ["0.001", "0.00125", "0.0015", "0.00175", "0.002"]);
    await half.close();
  }
  if (sevenRegimesPath) {
    const seven = await openReport(sevenRegimesPath, { width: 1280, height: 960 });
    const table = seven.getByRole("table");
    const regimeName = (regime) => new RegExp(`^Regime ${regime}\\b`);
    const regimeButton = (regime) => table.getByRole("button", { name: regimeName(regime) });
    assert.equal(await table.getByRole("button", { name: /^Regime \d+\b/ }).count(), 7);
    for (let regime = 1; regime <= 7; regime += 1) {
      assert.equal(await regimeButton(regime).isVisible(), true);
    }
    const colorOf = (regime) => regimeButton(regime).locator(".dot")
      .evaluate((dot) => getComputedStyle(dot).backgroundColor);
    assert.equal(await colorOf(1), await colorOf(7), "Fixture must exercise palette reuse");

    for (const [regime, branch] of [[1, 6], [7, 0]]) {
      const button = regimeButton(regime);
      await button.click();
      assert.match(await seven.locator("#path-count").textContent(), new RegExp(`^Regime ${regime} ·`));
      const ids = await seven.locator("#path li > span")
        .evaluateAll((labels) => labels.map((label) => label.firstChild.textContent));
      assert.deepEqual(ids, [`fixed-${branch}`, `target-${branch}`]);
      const current = table.locator('tr[aria-current="true"]');
      assert.equal(await current.count(), 1);
      assert.equal(await current.getByRole("button", { name: regimeName(regime) }).count(), 1);
    }
    await seven.close();
  }
  assert.deepEqual(errors, [], "The standalone reports must load without browser errors");
  assert.equal(requests.every((url) => url.startsWith("file:") || url.startsWith("data:")), true);
  console.log("Offline report browser smoke passed (keyboard, exact switch, interval, mobile)" +
    (halfSwitchPath ? "; fractional milliseconds and tick labels passed" : "") +
    (sevenRegimesPath ? "; seven regimes with a reused palette passed" : "") + ".");
} finally {
  await browser.close();
}
