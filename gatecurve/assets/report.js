"use strict";

const data = JSON.parse(document.getElementById("gatecurve-data").textContent);
const canvas = document.getElementById("curve");
const slider = document.getElementById("factor");
const fractionOutput = document.getElementById("fraction");
const presets = document.getElementById("presets");
const switchPicker = document.getElementById("switch-point");
const primaryPath = {
  list: document.getElementById("path"),
  summary: document.getElementById("path-summary"),
  toggle: document.getElementById("toggle-path"),
  toggleLabel: "full path",
};
const tiedPath = {
  list: document.getElementById("tied-path"),
  summary: document.getElementById("tied-path-summary"),
  toggle: document.getElementById("toggle-tied-path"),
  toggleLabel: "tied path",
};
const tiedWitness = document.getElementById("tied-witness");
const tiedPathCount = document.getElementById("tied-path-count");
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
  const numerator = Number(a);
  const denominator = Number(b);
  if (Number.isFinite(numerator) && Number.isFinite(denominator)) return numerator / denominator;
  // An exact CLI decimal may have too many digits to convert either term directly.
  const scale = 1_000_000_000_000n;
  return Number(a * scale / b) / Number(scale);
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

const presetButtons = new Map(Array.from(presets.querySelectorAll("button"), (button) => [button.dataset.point, button]));
const intervalButtons = Array.from(document.querySelectorAll("button[data-segment]"));
const intervalRows = intervalButtons.map((button) => button.closest("tr"));
const initialSelection = parseFraction(data.initial_selection);
const initialSetting = fractionOutput.textContent;
let selected = initialSelection;
let activeIndex = -1;
let tiedIndex = -1;
let activePreset = presets.querySelector('[aria-pressed="true"]');
let activeRow = document.querySelector('tr[aria-current="true"]');

function setText(element, text) {
  if (element.textContent !== text) element.textContent = text;
}

function witnessLength(segment) {
  return data.path_prefix.length + segment.path.length;
}

function jobCountLabel(count) {
  return numberFormat.format(count) + (count === 1 ? " job" : " jobs");
}

function witnessSummary(segment, count, jobCount) {
  const first = data.path_prefix[0] ?? segment.path[0];
  const last = segment.path[segment.path.length - 1] ?? data.path_prefix[data.path_prefix.length - 1];
  return count === 1 ? jobCount + ", " + first : jobCount + " from " + first + " to " + last;
}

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
  setText(durationAxis, relative ? "Seconds above zero-time limit" : "Pipeline duration (s)");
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
    ctx.strokeStyle = "#d9d9d9";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(left, py);
    ctx.lineTo(right, py);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.fillStyle = "#555555";
    ctx.fillText(label, left - 8, py);
  }

  for (const value of [1, 0.75, 0.5, 0.25, 0]) {
    const px = x(value);
    ctx.strokeStyle = "#e6e6e6";
    ctx.beginPath();
    ctx.moveTo(px, top);
    ctx.lineTo(px, bottom);
    ctx.stroke();
    ctx.textAlign = "center";
    ctx.fillStyle = "#555555";
    ctx.fillText(value * 100 + "%", px, bottom + 14);
  }

  for (let index = 0; index < segments.length; index++) {
    const segment = segments[index];
    const a = at(segment, segment.hi);
    const b = at(segment, segment.lo);
    const gradient = ctx.createLinearGradient(0, top, 0, bottom);
    gradient.addColorStop(0, segment.color + "22");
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
    ctx.fillStyle = "#ffffff";
    ctx.fill();
    ctx.strokeStyle = "#333333";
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
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(cx - badgeWidth / 2, cy - 7, badgeWidth, 14);
    ctx.textAlign = "center";
    ctx.fillStyle = "#111111";
    ctx.fillText(label, cx, cy);
  }

  const active = segments[activeIndex];
  const [px, py] = at(active, selected);
  ctx.beginPath();
  ctx.setLineDash([3, 4]);
  ctx.moveTo(px, py + 8);
  ctx.lineTo(px, bottom);
  ctx.strokeStyle = "#555555";
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.setLineDash([]);

  ctx.beginPath();
  ctx.arc(px, py, 9, 0, 2 * Math.PI);
  ctx.fillStyle = "#ffffff";
  ctx.fill();
  ctx.strokeStyle = "#111111";
  ctx.lineWidth = 2;
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(px, py, 4.2, 0, 2 * Math.PI);
  ctx.fillStyle = active.color;
  ctx.fill();
}

function addPathRow(fragment, id, job) {
  const row = document.createElement("li");
  const label = document.createElement("span");
  label.textContent = job.label ?? id;
  if (job.label) {
    const key = document.createElement("small");
    key.className = "job-key";
    key.textContent = "ID: " + id;
    label.append(key);
  }
  if (job.target) {
    const badge = document.createElement("small");
    badge.textContent = "Targeted";
    label.append(badge);
  }
  const time = document.createElement("strong");
  row.append(label, time);
  fragment.append(row);
  return time;
}

function updatePathVisibility(witness, segment, show, reuseInitialRows = false) {
  const { list, summary, toggle, toggleLabel } = witness;
  witness.variableTimes = [];
  if (show) {
    const fragment = reuseInitialRows ? null : document.createDocumentFragment();
    const path = data.path_prefix.concat(segment.path);
    for (const [index, id] of path.entries()) {
      const job = data.jobs[id];
      const duration = BigInt(job.duration);
      const queue = BigInt(job.queue ?? 0);
      const time = fragment ? addPathRow(fragment, id, job) : list.children[index].lastElementChild;
      if (job.target && duration !== 0n) witness.variableTimes.push([time, duration, queue]);
      else if (fragment) time.textContent = durationText(duration + queue, 1n);
    }
    if (fragment) {
      list.replaceChildren(fragment);
      list.scrollTop = 0;
    }
  } else if (list.firstElementChild) {
    list.replaceChildren();
  }
  const longPath = witnessLength(segment) > data.inline_path_limit;
  list.hidden = !show;
  summary.hidden = !longPath || show;
  toggle.hidden = !longPath;
  toggle.setAttribute("aria-expanded", String(longPath && show));
  setText(toggle, (show && longPath ? "Hide " : "Show ") + toggleLabel);
}

function updatePathTimes({ variableTimes }, [a, b]) {
  const formattedTimes = new Map();
  for (const [time, duration, queue] of variableTimes) {
    const numerator = duration * a + queue * b;
    if (!formattedTimes.has(numerator)) formattedTimes.set(numerator, durationText(numerator, b));
    setText(time, formattedTimes.get(numerator));
  }
}

function updateTiedWitness(nextIndex, initial) {
  if (nextIndex === tiedIndex) return;
  tiedIndex = nextIndex;
  tiedWitness.hidden = tiedIndex < 0;
  if (tiedWitness.hidden) {
    tiedPath.list.replaceChildren();
    tiedPath.variableTimes = [];
    return;
  }
  const tied = segments[tiedIndex];
  const count = witnessLength(tied);
  const jobCount = jobCountLabel(count);
  setText(tiedPathCount, "Regime " + tied.regime + " · " + jobCount);
  setText(tiedPath.summary, witnessSummary(tied, count, jobCount));
  tiedPath.list.style.setProperty("--path-color", tied.color);
  updatePathVisibility(tiedPath, tied, count <= data.inline_path_limit, initial);
  updatePathTimes(tiedPath, selected);
}

function update(point) {
  if (activeIndex >= 0 && compare(selected, point) === 0) return;
  selected = point;
  const [a, b] = selected;
  const initial = activeIndex < 0;
  const nextIndex = segments.findIndex((segment) => compare(segment.lo, point) <= 0
    && compare(point, segment.hi) <= 0);
  const active = segments[nextIndex];
  const count = witnessLength(active);
  const jobCount = jobCountLabel(count);
  const summary = witnessSummary(active, count, jobCount);
  if (activeIndex !== nextIndex) {
    activeIndex = nextIndex;
    setText(primaryPath.summary, summary);
    setText(pathCount, "Regime " + active.regime + " · " + jobCount);
    primaryPath.list.style.setProperty("--path-color", active.color);
    updatePathVisibility(primaryPath, active, count <= data.inline_path_limit, initial);
  }
  updatePathTimes(primaryPath, point);

  const numerator = durationNumerator(active, point);
  const modeled = durationText(numerator, b);
  const savings = durationText(baseline * b - numerator, b);
  setText(document.getElementById("current"), modeled);
  setText(document.getElementById("savings"), savings + " saved against baseline");

  const rangeValue = String((2000n * a + b) / (2n * b));
  const isSwitch = activeIndex + 1 < segments.length && compare(active.lo, point) === 0;
  const switchValue = isSwitch ? fractionText(point) : "";
  let setting;
  if (initial || compare(point, initialSelection) === 0) {
    setting = initialSetting;
  } else if (isSwitch) {
    setting = switchValue + " remaining · " + fractionText([b, a]) + "× speedup";
  } else {
    setting = ratioLabel(100n * a, b) + "% remaining";
    if (a !== 0n) setting += " · " + ratioLabel(b, a) + "× speedup";
    if (compare(point, [BigInt(rangeValue), 1000n]) !== 0) setting += " · exact " + fractionText(point);
  }
  setText(fractionOutput, setting);
  if (slider.value !== rangeValue) slider.value = rangeValue;
  if (slider.getAttribute("aria-valuetext") !== setting) slider.setAttribute("aria-valuetext", setting);

  if (switchPicker && switchPicker.value !== switchValue) switchPicker.value = switchValue;
  if (boundary.hidden === isSwitch) boundary.hidden = !isSwitch;
  if (isSwitch) {
    setText(boundary, "Path switch at " + fractionText(point)
      + ". Regimes " + active.regime + " and " + segments[activeIndex + 1].regime + " tie at this point.");
  }
  updateTiedWitness(isSwitch ? activeIndex + 1 : -1, initial);
  const nextPreset = presetButtons.get(fractionText(point));
  if (activePreset !== nextPreset) {
    activePreset?.setAttribute("aria-pressed", "false");
    nextPreset?.setAttribute("aria-pressed", "true");
    activePreset = nextPreset;
  }
  const nextRow = intervalRows[activeIndex];
  if (activeRow !== nextRow) {
    activeRow?.removeAttribute("aria-current");
    nextRow.setAttribute("aria-current", "true");
    activeRow = nextRow;
  }
  setText(document.getElementById("live"), setting + ". Modeled duration " + modeled
    + ". Critical path in regime " + active.regime + ", " + summary + "."
    + (isSwitch ? " " + boundary.textContent : ""));
  drawCurve();
}

for (const [point, button] of presetButtons) {
  button.addEventListener("click", () => update(parseFraction(point)));
}
switchPicker?.addEventListener("change", () => {
  if (switchPicker.value) update(parseFraction(switchPicker.value));
});
for (const button of intervalButtons) {
  button.addEventListener("click", () => {
    const { lo: [a, b], hi: [c, d] } = segments[Number(button.dataset.segment)];
    update(fraction(a * d + c * b, 2n * b * d));
  });
}
slider.addEventListener("input", () => update(fraction(BigInt(slider.value), 1000n)));
primaryPath.toggle.addEventListener("click", () => {
  updatePathVisibility(primaryPath, segments[activeIndex], primaryPath.list.hidden);
  updatePathTimes(primaryPath, selected);
});
tiedPath.toggle.addEventListener("click", () => {
  updatePathVisibility(tiedPath, segments[tiedIndex], tiedPath.list.hidden);
  updatePathTimes(tiedPath, selected);
});
update(selected);
new ResizeObserver(drawCurve).observe(canvas.parentElement);
for (const button of intervalButtons) button.disabled = false;
presets.hidden = false;
slider.disabled = false;
