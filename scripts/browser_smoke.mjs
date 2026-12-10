import assert from "node:assert/strict";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [demoPath, halfSwitchPath, sevenRegimesPath, nearCapPath, largeMultiPath, denseSwitchPath] = process.argv.slice(2);
if (!demoPath) {
  throw new Error("Usage: node scripts/browser_smoke.mjs DEMO [HALF_SWITCH [SEVEN_REGIMES [NEAR_CAP [LARGE_MULTI [DENSE_SWITCHES]]]]]");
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
  assert.equal(await demo.locator(".floor-setting").textContent(), "No further savings beyond 5× speedup.");
  assert.equal(await demo.locator("#tied-witness").isVisible(), false);
  const slider = demo.locator("#factor");
  const mainPoints = await demo.locator("#presets button").evaluateAll((buttons) => buttons.map((button) => button.dataset.point));
  assert.deepEqual(mainPoints, ["1", "1/2", "0"]);
  const switchPicker = demo.getByRole("combobox", { name: "Exact switch" });
  assert.equal(await switchPicker.locator('option[value="1/5"]').textContent(), "1/5 remaining · 5× speedup");
  await slider.focus();
  await slider.press("ArrowLeft");
  assert.notEqual(await slider.inputValue(), "500");
  assert.notEqual(await demo.locator("#current").textContent(), "228 s");
  await slider.evaluate((element) => {
    element.value = "333";
    element.dispatchEvent(new Event("input", { bubbles: true }));
  });
  assert.match(await demo.locator("#fraction").textContent(), /≈ 3× speedup/);
  await switchPicker.focus();
  await demo.keyboard.type("1/5");
  assert.equal(await switchPicker.inputValue(), "1/5");
  assert.equal(await demo.locator("#current").textContent(), "200 s");
  assert.equal(await demo.locator("#fraction").textContent(), "1/5 remaining · 5× speedup");
  assert.match(await demo.locator("#boundary").textContent(), /Path switch at 1\/5\. Regimes 3 and 4 tie/);
  assert.equal(await demo.locator("#tied-witness").isVisible(), true);
  assert.match(await demo.locator("#path").textContent(), /docs-build/);
  assert.match(await demo.locator("#tied-path").textContent(), /security-scan/);
  assert.match(await demo.locator("#live").textContent(), /Regimes 3 and 4 tie/);
  await demo.locator("details.intervals > summary").click();
  await demo.locator('button[data-segment="3"]').click();
  assert.match(await demo.locator("#path-count").textContent(), /^Regime 4 ·/);
  assert.equal(await demo.locator("#boundary").isVisible(), false);
  assert.equal(await demo.locator("#tied-witness").isVisible(), false);
  assert.equal(await demo.locator("#tied-path > li").count(), 0);
  assert.equal(await switchPicker.inputValue(), "");
  await demo.close();

  const mobile = await openReport(demoPath, { width: 390, height: 844 });
  const targetedJobs = mobile.locator("#targeted-jobs");
  const targetList = targetedJobs.locator("ul");
  assert.equal(await targetList.isVisible(), false);
  await targetedJobs.locator("summary").press("Enter");
  assert.equal(await targetList.isVisible(), true);
  assert.deepEqual(await targetList.locator("li").allTextContents(), ["compile-native", "unit-tests", "docs-build"]);
  const fits = await mobile.evaluate(() => document.documentElement.scrollWidth === innerWidth);
  assert.equal(fits, true, "The report must fit the mobile viewport");
  await targetedJobs.locator("summary").press("Enter");
  assert.equal(await targetList.isVisible(), false);
  await mobile.close();

  if (halfSwitchPath) {
    const half = await openReport(halfSwitchPath, { width: 1000, height: 860 });
    const preset = half.locator('button[data-point="1/2"]');
    assert.equal(await preset.count(), 1);
    assert.equal(await preset.textContent(), "2×");
    assert.equal(await half.getByRole("combobox", { name: "Exact switch" }).inputValue(), "1/2");
    await preset.click();
    assert.match(await half.locator("#boundary").textContent(), /Regimes 1 and 2 tie/);
    assert.deepEqual(await half.locator("#path strong").allTextContents(), ["1/2 ms", "1/2 ms"]);
    assert.deepEqual(await half.locator("#tied-path strong").allTextContents(), ["0.001 s"]);
    assert.deepEqual(await half.evaluate(() => Array.from(window.axisLabels)),
      ["0.001", "0.00125", "0.0015", "0.00175", "0.002"]);
    await half.close();
  }
  if (denseSwitchPath) {
    const dense = await openReport(denseSwitchPath, { width: 390, height: 844 });
    const picker = dense.getByRole("combobox", { name: "Exact switch" });
    assert.equal(await dense.locator("#presets button").count(), 3);
    assert.equal(await picker.locator("option:enabled").count(), 95);
    assert.equal(await picker.locator('option[value="95/96"]').textContent(), "95/96 remaining · 96/95× speedup");
    assert.equal(await dense.evaluate(() => document.documentElement.scrollWidth), 390);
    await picker.focus();
    await dense.keyboard.type("1/96");
    assert.equal(await picker.inputValue(), "1/96");
    assert.equal(await dense.locator("#fraction").textContent(), "1/96 remaining · 96× speedup");
    assert.match(await dense.locator("#boundary").textContent(), /Regimes 95 and 96 tie/);
    assert.equal(await dense.locator("#path > li").count(), 0);
    assert.equal(await dense.locator("#tied-path > li").count(), 0);
    assert.match(await dense.locator("#tied-path-summary").textContent(), /target-0/);
    await dense.getByRole("button", { name: "Show full path" }).press("Enter");
    assert.equal(await dense.locator("#path > li").count(), 258);
    assert.match(await dense.locator("#path > li").last().textContent(), /target-1/);
    assert.equal(await dense.locator("#tied-path > li").count(), 0);
    await dense.getByRole("button", { name: "Show tied path" }).press("Enter");
    assert.equal(await dense.locator("#tied-path > li").count(), 258);
    assert.match(await dense.locator("#tied-path > li").last().textContent(), /target-0/);
    assert.equal(await dense.locator("#path > li").count(), 258);
    await dense.getByRole("button", { name: "Baseline" }).click();
    assert.equal(await dense.locator("#tied-path > li").count(), 0);
    assert.equal(await dense.locator("#tied-witness").isVisible(), false);
    await dense.close();
  }
  if (sevenRegimesPath) {
    const seven = await openReport(sevenRegimesPath, { width: 1280, height: 960 });
    await seven.locator("details.intervals > summary").click();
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
  if (nearCapPath) {
    const staticReport = await browser.newPage({ javaScriptEnabled: false, offline: true });
    await staticReport.goto(pathToFileURL(resolve(nearCapPath)).href);
    assert.equal(await staticReport.locator("#factor").isDisabled(), true);
    await staticReport.locator("details.intervals > summary").click();
    assert.equal(await staticReport.getByRole("button", { name: /^Regime 1\b/ }).isDisabled(), true);
    await staticReport.close();
    const nearCap = await openReport(nearCapPath, { width: 1280, height: 960 });
    const rows = nearCap.locator("#path > li");
    assert.equal(await rows.count(), 0);
    await nearCap.getByRole("button", { name: "Show full path" }).click();
    assert.equal(await rows.count(), 10_000);
    const firstRow = await rows.first().elementHandle();
    const lastRow = await rows.last().elementHandle();
    const fixedText = await rows.nth(1).locator("strong").evaluateHandle((time) => time.firstChild);
    const oldTargetTime = await rows.first().locator("strong").textContent();
    const nearCapSlider = nearCap.locator("#factor");
    await nearCapSlider.press("ArrowLeft");
    assert.equal(await rows.first().evaluate((row, oldRow) => row === oldRow, firstRow), true);
    assert.equal(await rows.last().evaluate((row, oldRow) => row === oldRow, lastRow), true);
    assert.equal(await rows.nth(1).locator("strong").evaluate((time, oldText) => time.firstChild === oldText, fixedText), true);
    assert.notEqual(await rows.first().locator("strong").textContent(), oldTargetTime);
    const announcement = await nearCap.locator("#live").textContent();
    assert.match(announcement, /10,000 jobs from j0 to j9999/);
    assert.ok(announcement.length < 300, "The aria-live path summary must stay short");
    await nearCap.close();
  }
  if (largeMultiPath) {
    const large = await openReport(largeMultiPath, { width: 1280, height: 960 });
    await large.locator("details.intervals > summary").click();
    const table = large.getByRole("table");
    const rows = large.locator("#path > li");
    const toggle = large.getByRole("button", { name: "Show full path" });
    assert.equal(await table.getByRole("button", { name: /^Regime \d+\b/ }).count(), 24);
    assert.equal(await rows.count(), 0);
    await table.getByRole("button", { name: /^Regime 1\b/ }).click();
    assert.match(await large.locator("#path-summary").textContent(), /9,002 jobs from chain-0 to target-23/);
    await toggle.click();
    assert.equal(await rows.count(), 9002);
    assert.match(await rows.first().textContent(), /chain-0/);
    assert.match(await rows.last().textContent(), /target-23/);
    await table.getByRole("button", { name: /^Regime 24\b/ }).click();
    assert.equal(await rows.count(), 0);
    assert.match(await large.locator("#path-summary").textContent(), /9,002 jobs from chain-0 to target-0/);
    assert.equal(await toggle.getAttribute("aria-expanded"), "false");
    await toggle.click();
    assert.equal(await rows.count(), 9002);
    assert.match(await rows.last().textContent(), /target-0/);
    assert.match(await table.locator('tr[aria-current="true"]').textContent(), /Regime 24/);
    await large.evaluate(() => {
      window.selectionMutations = [];
      new MutationObserver((changes) => {
        window.selectionMutations.push(...changes.map((change) => change.attributeName));
      }).observe(document.body, { subtree: true, attributeFilter: ["aria-current", "aria-pressed"] });
    });
    await large.locator("#factor").press("ArrowLeft");
    assert.deepEqual(await large.evaluate(() => window.selectionMutations), []);
    await large.getByRole("button", { name: "Hide full path" }).click();
    assert.equal(await rows.count(), 0);
    await large.close();
  }
  assert.deepEqual(errors, [], "The standalone reports must load without browser errors");
  assert.equal(requests.every((url) => url.startsWith("file:") || url.startsWith("data:")), true);
  console.log("Offline report browser smoke passed (keyboard, exact switch with both paths, interval, mobile target list)" +
    (halfSwitchPath ? "; fractional milliseconds and tick labels passed" : "") +
    (sevenRegimesPath ? "; seven regimes with a reused palette passed" : "") +
    (nearCapPath ? "; 10,000 witness rows reused with a short announcement" : "") +
    (largeMultiPath ? "; 24 regimes with 9,002-job witnesses expanded on demand" : "") +
    (denseSwitchPath ? "; 95 exact switches navigable by keyboard" : "") + ".");
} finally {
  await browser.close();
}
