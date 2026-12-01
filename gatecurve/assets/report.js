"use strict";

const data = JSON.parse(document.getElementById("gatecurve-data").textContent);
const canvas = document.getElementById("curve");
const slider = document.getElementById("factor");
const presets = document.getElementById("presets");
const pathList = document.getElementById("path");
const boundary = document.getElementById("boundary");
const pathCount = document.getElementById("path-count");
const durationAxis = document.getElementById("duration-axis");
const numberFormat = new Intl.NumberFormat("en-US");
const baseline = BigInt(data.baseline);
const floor = BigInt(data.floor);

function fraction(numerator, denominator = 1n) {
  let a = numerator;
  let b = denominator;
  while (b !== 0n) {
    [a, b] = [b, a % b];
  }
  return [numerator / a, denominator / a];
}

function parseFraction(text) {
  const [a, b = "1"] = text.split("/");
  return [BigInt(a), BigInt(b)];
}

function compare([a, b], [c, d]) {
  const difference = a * d - c * b;
  if (difference === 0n) return 0;
  return difference > 0n ? 1 : -1;
}

function approximate([a, b]) {
  return Number(a) / Number(b);
}

function fractionText([a, b]) {
  return b === 1n ? String(a) : a + "/" + b;
}

function decimalLabel(amount, places) {
  const divisor = 10n ** BigInt(places);
  const whole = numberFormat.format(amount / divisor);
  const decimal = String(amount % divisor).padStart(places, "0").replace(/0+$/, "");
  return whole + (decimal ? "." + decimal : "");
}

function ratioLabel(numerator, denominator) {
  const scaled = numerator * 100n;
  const rounded = (scaled * 2n + denominator) / (denominator * 2n);
  const prefix = rounded * denominator === scaled ? "" : "≈ ";
  return prefix + decimalLabel(rounded, 2);
}

function durationText(numerator, denominator) {
  const [n, d] = fraction(numerator, denominator);
  if (d === 1n) return decimalLabel(n, 3) + " s";
  const exact = numberFormat.format(n) + "/" + numberFormat.format(d) + " ms";
  if (n < d) return exact;
  let milliseconds = n / d;
  const remainder = (n % d) * 2n;
  if (remainder > d || (remainder === d && milliseconds % 2n === 1n)) {
    milliseconds += 1n;
  }
  return "≈ " + decimalLabel(milliseconds, 3) + " s (" + exact + ")";
}

const segments = data.segments.map((segment) => ({
  ...segment,
  lo: parseFraction(segment.lo),
  hi: parseFraction(segment.hi),
  fixed: BigInt(segment.fixed),
  targeted: BigInt(segment.targeted),
}));

const presetButtons = Array.from(presets.querySelectorAll("button"));
const intervalButtons = Array.from(document.querySelectorAll("button[data-segment]"));
let selected = [1n, 2n];
let displayedRegime = null;
let variableTimes = [];

function durationNumerator(segment, [a, b]) {
  return segment.fixed * b + segment.targeted * a;
}

function drawCurve() {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width, height } = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const deviceScale = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * deviceScale);
  canvas.height = Math.round(height * deviceScale);
  ctx.scale(deviceScale, deviceScale);

  const axisFont = getComputedStyle(document.documentElement).getPropertyValue("--mono");
  ctx.font = (width < 400 ? "10px " : "12px ") + axisFont;
  // Subtract exact integers before projection so a large baseline cannot erase
  // the plotted variation of a small intervention.
  const span = baseline - floor;
  const delta = Number(span);
  const relative = span > 0n && floor >= 1000000000n && span * 10000n < floor;
  durationAxis.textContent = relative ? "Seconds above zero-time limit" : "Pipeline duration (s)";
  const domain = Math.max(1, delta);
  const chartLow = Math.max(-Number(floor), -domain * 0.12);
  const chartHigh = delta + domain * 0.12;
  const tickOffsets = span === 0n ? [0n] : [0n, span, span * 2n, span * 3n, span * 4n];
  const yTicks = tickOffsets.map((quarters) => {
    const ticksFromZero = relative ? quarters : floor * 4n + quarters;
    return { offset: Number(quarters) / 4, label: decimalLabel(ticksFromZero * 25n, 5) };
  });
  const labelWidth = Math.max(...yTicks.map(({ label }) => ctx.measureText(label).width));
  const left = Math.ceil(labelWidth + 18);
  const right = width - 17;
  const top = 14;
  const bottom = height - 26;
  const x = (value) => left + (right - left) * (1 - value);
  const y = (value) => bottom - (bottom - top) * (value - chartLow) / (chartHigh - chartLow);
  const at = (segment, point) => {
    const offset = durationNumerator(segment, point) - floor * point[1];
    return [x(approximate(point)), y(approximate([offset, point[1]]))];
  };

  ctx.textBaseline = "middle";
  for (const { offset, label } of yTicks) {
    const py = y(offset);
    ctx.strokeStyle = "#354154";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(left, py);
    ctx.lineTo(right, py);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.fillStyle = "#b3bed1";
    ctx.fillText(label, left - 8, py);
  }

  for (const value of [1, 0.75, 0.5, 0.25, 0]) {
    const px = x(value);
    ctx.strokeStyle = "#2c3749";
    ctx.beginPath();
    ctx.moveTo(px, top);
    ctx.lineTo(px, bottom);
    ctx.stroke();
    ctx.textAlign = "center";
    ctx.fillStyle = "#b3bed1";
    ctx.fillText(value * 100 + "%", px, bottom + 14);
  }

  for (let index = 0; index < segments.length; index++) {
    const segment = segments[index];
    const a = at(segment, segment.hi);
    const b = at(segment, segment.lo);
    const gradient = ctx.createLinearGradient(0, top, 0, bottom);
    gradient.addColorStop(0, segment.color + "40");
    gradient.addColorStop(1, segment.color + "05");
    ctx.fillStyle = gradient;
    ctx.beginPath();
    ctx.moveTo(a[0], bottom);
    ctx.lineTo(...a);
    ctx.lineTo(...b);
    ctx.lineTo(b[0], bottom);
    ctx.closePath();
    ctx.fill();

    ctx.strokeStyle = segment.color;
    ctx.lineWidth = 4;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(...a);
    ctx.lineTo(...b);
    ctx.stroke();
  }

  for (const segment of segments.slice(0, -1)) {
    const [px, py] = at(segment, segment.lo);
    ctx.beginPath();
    ctx.arc(px, py, 4.7, 0, 2 * Math.PI);
    ctx.fillStyle = "#10141c";
    ctx.fill();
    ctx.strokeStyle = "#e5edf8";
    ctx.lineWidth = 1.8;
    ctx.stroke();
  }

  for (const segment of segments) {
    const [ax, ay] = at(segment, segment.hi);
    const [bx, by] = at(segment, segment.lo);
    const label = String(segment.regime);
    const badgeWidth = Math.ceil(ctx.measureText(label).width + 10);
    if (bx - ax < badgeWidth + 8) continue;
    const cx = (ax + bx) / 2;
    const cy = Math.max(8, (ay + by) / 2 - 15);
    ctx.fillStyle = "#10141c";
    ctx.fillRect(cx - badgeWidth / 2, cy - 7, badgeWidth, 14);
    ctx.textAlign = "center";
    ctx.fillStyle = "#f7f9fb";
    ctx.fillText(label, cx, cy);
  }

  const active = segments.find((segment) => compare(segment.lo, selected) <= 0
    && compare(selected, segment.hi) <= 0);
  const [px, py] = at(active, selected);
  ctx.beginPath();
  ctx.setLineDash([3, 4]);
  ctx.moveTo(px, py + 8);
  ctx.lineTo(px, bottom);
  ctx.strokeStyle = "#d6e2f2";
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.setLineDash([]);

  ctx.beginPath();
  ctx.arc(px, py, 9, 0, 2 * Math.PI);
  ctx.fillStyle = "#131c27";
  ctx.fill();
  ctx.strokeStyle = "#f7f9fb";
  ctx.lineWidth = 2;
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(px, py, 4.2, 0, 2 * Math.PI);
  ctx.fillStyle = active.color;
  ctx.fill();
}

function addPathRow(fragment, id, targeted) {
  const row = document.createElement("li");
  const label = document.createElement("span");
  label.textContent = id;
  if (targeted) {
    const badge = document.createElement("small");
    badge.textContent = "Targeted";
    label.append(badge);
  }
  const time = document.createElement("strong");
  row.append(label, time);
  fragment.append(row);
  return time;
}

function updatePath(active, [a, b]) {
  const count = active.path.length;
  const jobCount = numberFormat.format(count) + (count === 1 ? " job" : " jobs");
  if (displayedRegime !== active.regime) {
    // The initial HTML already has the first selected path and its labels.
    const fragment = displayedRegime === null ? null : document.createDocumentFragment();
    variableTimes = [];
    for (const [index, id] of active.path.entries()) {
      const job = data.jobs[id];
      const duration = BigInt(job.duration);
      const time = fragment ? addPathRow(fragment, id, job.target) : pathList.children[index].lastElementChild;
      if (job.target && duration !== 0n) variableTimes.push([time, duration]);
      else if (fragment) time.textContent = durationText(duration, 1n);
    }
    if (fragment) pathList.replaceChildren(fragment);
    pathList.style.setProperty("--path-color", active.color);
    pathCount.textContent = "Regime " + active.regime + " · " + jobCount;
    displayedRegime = active.regime;
  }

  const formattedTimes = new Map();
  for (const [time, duration] of variableTimes) {
    if (!formattedTimes.has(duration)) formattedTimes.set(duration, durationText(duration * a, b));
    const text = formattedTimes.get(duration);
    if (time.textContent !== text) time.textContent = text;
  }

  const first = active.path[0];
  if (count === 1) return jobCount + ", " + first;
  return jobCount + " from " + first + " to " + active.path[count - 1];
}

function update(point) {
  selected = point;
  const [a, b] = selected;
  const activeIndex = segments.findIndex((segment) => compare(segment.lo, point) <= 0
    && compare(point, segment.hi) <= 0);
  const active = segments[activeIndex];
  const numerator = durationNumerator(active, point);
  const modeled = durationText(numerator, b);
  const savings = durationText(baseline * b - numerator, b);
  document.getElementById("current").textContent = modeled;
  document.getElementById("savings").textContent = savings + " saved against baseline";

  const percent = ratioLabel(100n * a, b);
  let setting = percent + "% remaining";
  if (a !== 0n) {
    const speedup = ratioLabel(b, a);
    setting += " · " + speedup + "× speedup";
  }
  if (compare(point, [BigInt(Math.round(1000 * approximate(point))), 1000n]) !== 0) {
    setting += " · exact " + fractionText(point);
  }
  document.getElementById("fraction").textContent = setting;
  slider.value = Math.round(1000 * approximate(point));
  slider.setAttribute("aria-valuetext", setting);

  const pathSummary = updatePath(active, point);

  const isSwitch = activeIndex + 1 < segments.length && compare(active.lo, point) === 0;
  boundary.hidden = !isSwitch;
  if (isSwitch) {
    boundary.textContent = "Path switch at " + fractionText(point)
      + ". Regimes " + active.regime + " and " + segments[activeIndex + 1].regime + " tie at this point.";
  }
  for (const button of presetButtons) {
    const pressed = compare(parseFraction(button.dataset.point), point) === 0;
    button.setAttribute("aria-pressed", String(pressed));
  }
  for (const [index, button] of intervalButtons.entries()) {
    const row = button.closest("tr");
    if (index === activeIndex) row.setAttribute("aria-current", "true");
    else row.removeAttribute("aria-current");
  }
  document.getElementById("live").textContent = setting + ". Modeled duration " + modeled
    + ". Critical path in regime " + active.regime + ", " + pathSummary + ".";
  drawCurve();
}

for (const button of presetButtons) {
  button.addEventListener("click", () => update(parseFraction(button.dataset.point)));
}
for (const button of intervalButtons) {
  button.addEventListener("click", () => {
    const { lo: [a, b], hi: [c, d] } = segments[Number(button.dataset.segment)];
    update(fraction(a * d + c * b, 2n * b * d));
  });
}
slider.addEventListener("input", () => update(fraction(BigInt(slider.value), 1000n)));
presets.hidden = false;
slider.disabled = false;
new ResizeObserver(drawCurve).observe(canvas.parentElement);
update(selected);
