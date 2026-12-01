"use strict";

const data = JSON.parse(document.getElementById("gatecurve-data").textContent);
const canvas = document.getElementById("curve");
const slider = document.getElementById("factor");
const presets = document.getElementById("presets");
const pathList = document.getElementById("path");
const boundary = document.getElementById("boundary");
const pathCount = document.getElementById("path-count");
const numberFormat = new Intl.NumberFormat("en-US");
const durationFormat = new Intl.NumberFormat("en-US", { maximumFractionDigits: 3 });
const fractionFormat = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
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

function seconds(numerator, denominator) {
  let milliseconds = numerator / denominator;
  const remainder = (numerator % denominator) * 2n;
  if (remainder > denominator || (remainder === denominator && milliseconds % 2n === 1n)) {
    milliseconds += 1n;
  }
  const whole = numberFormat.format(milliseconds / 1000n);
  const decimal = String(milliseconds % 1000n).padStart(3, "0").replace(/0+$/, "");
  return whole + (decimal ? "." + decimal : "") + " s";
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
  const low = Number(floor) / 1000;
  const high = Number(baseline) / 1000;
  const delta = high - low;
  const domain = Math.max(1, delta);
  const chartLow = Math.max(0, low - domain * 0.12);
  const chartHigh = high + domain * 0.12;
  let labelWidth = 0;
  for (let index = 0; index <= 4; index++) {
    const value = low + (high - low) * index / 4;
    labelWidth = Math.max(labelWidth, ctx.measureText(durationFormat.format(value)).width);
  }
  const left = Math.ceil(labelWidth + 18);
  const right = width - 17;
  const top = 14;
  const bottom = height - 26;
  const x = (value) => left + (right - left) * (1 - value);
  const y = (value) => bottom - (bottom - top) * (value - chartLow) / (chartHigh - chartLow);
  const at = (segment, point) => {
    const time = Number(durationNumerator(segment, point)) / Number(point[1]) / 1000;
    return [x(approximate(point)), y(time)];
  };

  ctx.textBaseline = "middle";
  const yTicks = delta === 0 ? [low] : [low, low + delta / 4, low + delta / 2, high - delta / 4, high];
  for (const value of yTicks) {
    const py = y(value);
    ctx.strokeStyle = "#354154";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(left, py);
    ctx.lineTo(right, py);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.fillStyle = "#b3bed1";
    ctx.fillText(durationFormat.format(value), left - 8, py);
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

function update(point) {
  selected = point;
  const [a, b] = selected;
  const activeIndex = segments.findIndex((segment) => compare(segment.lo, point) <= 0
    && compare(point, segment.hi) <= 0);
  const active = segments[activeIndex];
  const numerator = durationNumerator(active, point);
  const modeled = seconds(numerator, b);
  const savings = seconds(baseline * b - numerator, b);
  document.getElementById("current").textContent = modeled;
  document.getElementById("savings").textContent = savings + " saved against baseline";

  const percent = fractionFormat.format(100 * approximate(point));
  let setting = percent + "% remaining";
  if (a !== 0n) {
    const speedup = fractionFormat.format(Number(b) / Number(a));
    setting += " · " + speedup + "× speedup";
  }
  if (compare(point, [BigInt(Math.round(1000 * approximate(point))), 1000n]) !== 0) {
    setting += " · exact " + fractionText(point);
  }
  document.getElementById("fraction").textContent = setting;
  slider.value = Math.round(1000 * approximate(point));
  slider.setAttribute("aria-valuetext", setting);

  const nodes = active.path.map((id) => {
    const job = data.jobs[id];
    const li = document.createElement("li");
    const label = document.createElement("span");
    label.textContent = id;
    if (job.target) {
      const badge = document.createElement("small");
      badge.textContent = "Targeted";
      label.append(badge);
    }
    const time = document.createElement("strong");
    time.textContent = seconds(BigInt(job.duration) * (job.target ? a : b), b);
    li.append(label, time);
    return li;
  });
  pathList.style.setProperty("--path-color", active.color);
  pathList.replaceChildren(...nodes);
  pathCount.textContent = nodes.length + (nodes.length === 1 ? " job" : " jobs");
  pathCount.hidden = false;

  const isSwitch = activeIndex + 1 < segments.length && compare(active.lo, point) === 0;
  boundary.hidden = !isSwitch;
  if (isSwitch) {
    boundary.textContent = "Path switch at " + fractionText(point)
      + ". The adjacent witness in the table ties at this point.";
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
    + ". Critical path " + active.path.join(", ") + ".";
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
