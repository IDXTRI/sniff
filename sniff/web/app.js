"use strict";
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const canvas = $("canvas"), pen = canvas.getContext("2d"), map = $("map"), mapPen = map.getContext("2d");
const LEVELS = { known: "Known", likely: "Likely", guess: "Only a guess", unknown: "Not understood" };
const POUR = 46; // room under the cords in which the signal pours down

let rec = null, width = 0, height = 0, laneTop = [], color = {}, cam = null, goal = null, active = -1, over = -1;
let playing = false, at = 0, spoken = -1, light = 0, last = 0, frame = 0, bytesTop = 0;

// ------------------------------------------------------------- recordings

function prepare(data) {
  for (const wire of data.wires) {
    const edges = new Float64Array(wire.steps.length);
    let sum = 0;
    for (let i = 0; i < edges.length; i++) edges[i] = sum += wire.steps[i];
    wire.edges = edges;
    const runs = Float64Array.from(edges.subarray(1, 4000), (e, i) => e - edges[i]).sort();
    wire.gap = runs.length ? runs[runs.length >> 1] : data.total; // the usual distance between two changes
    delete wire.steps;
  }
  data.bits = data.sentences.length ? data.sentences[0].bits : data.rate / 1e5;
  return data;
}

function firstAfter(list, value) { // first index with list[i] > value
  let a = 0, b = list.length;
  while (a < b) { const m = (a + b) >> 1; if (list[m] > value) b = m; else a = m + 1; }
  return a;
}

const article = (word) => (/^([aeiou]|LM|MCP|SHT|SSD|MPU|LIS)/i.test(word) ? "an " : "a ") + word;

function headline(data) {
  if (!data.buses.length) return "SNIFF hears nothing it can read";
  if (data.buses.length > 1) return `SNIFF hears ${["", "", "two", "three", "four"][data.buses.length] || data.buses.length} conversations at once`;
  const named = data.buses[0].talkers.filter((t) => t.chip);
  if (!named.length) return data.buses[0].level === "guess" ? "SNIFF hears something, but cannot read it" : "SNIFF hears a chip it does not know";
  if (named.length > 1) return `SNIFF hears ${named.length} chips on the same wires`;
  return `SNIFF hears ${named[0].level === "guess" ? "what may be " : ""}${article(named[0].what.replace(/^an? /i, ""))}`;
}

function show(data, sentence = -1) {
  rec = data;
  stop();
  active = over = spoken = -1;
  cam = goal = null;
  $("picked").textContent = data.title;
  document.title = `${data.title} in SNIFF`;
  $("title").textContent = headline(data);
  $("about").textContent = (data.about ? data.about + " " : "") + (data.simulated ? "This recording is simulated." : "");
  for (const b of $("menu").querySelectorAll("button")) b.setAttribute("aria-current", b.dataset.title === data.title);
  colors();
  flags();
  list();
  facts();
  resize();
  $("play").disabled = !data.sentences.length;
  if (data.sentences[sentence]) {
    choose(sentence);
  } else if (data.sentences.length && !calm.matches) {
    cam = null;
    play(true);
  } else {
    cam = goal = { at: data.total / 2, span: data.total * 1.02 };
    if (data.sentences.length) choose(0); else caption();
  }
}

function colors() {
  const css = getComputedStyle(document.documentElement);
  for (const name of ["wall", "wall-deep", "sheet", "ink", "ink-2", "mustard", "teal", "blue", "berry", "orange", "plum", "idle", "teal-soft", "berry-soft", "grey-soft"]) color[name] = css.getPropertyValue("--" + name).trim();
  if (!rec) return;
  for (const wire of rec.wires) {
    const second = wire.bus % 2 === 1;
    wire.paint = wire.bus === null ? "idle" : { SCL: second ? "orange" : "mustard", SCK: second ? "orange" : "mustard", CS: "plum", MISO: "blue" }[wire.short] || (second ? "berry" : "teal");
  }
}

const soft = (s) => s.level === "unknown" ? "grey-soft" : s.bus % 2 ? "berry-soft" : "teal-soft";

// ------------------------------------------------------------- words

const clock = (sample) => {
  const ms = sample / rec.rate * 1000;
  return ms >= 10000 ? (ms / 1000).toFixed(2) + " s" : ms >= 100 ? ms.toFixed(0) + " ms" : ms >= 1 ? ms.toFixed(1) + " ms" : (ms * 1000).toFixed(0) + " µs";
};

function list() {
  const box = $("list");
  box.replaceChildren();
  if (!rec.sentences.length) {
    const li = el("li");
    li.append(el("p", "more quietly", "There is nothing to translate."));
    box.append(li);
    return;
  }
  let from = 0;
  const add = () => {
    const until = Math.min(from + 400, rec.sentences.length);
    for (; from < until; from++) {
      const s = rec.sentences[from], i = from, li = el("li"), line = el("button", "line");
      line.style.setProperty("--thread", `var(--${s.level === "unknown" ? "idle" : s.bus % 2 ? "berry" : "teal"})`);
      line.append(el("time", "", clock(s.start)), el("span", "what", s.text), el("span", "stitch " + s.level, LEVELS[s.level]));
      line.addEventListener("click", () => { stop(); choose(i); });
      let wait = 0;
      line.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") wait = setTimeout(() => { stop(); choose(i, false); }, 90); });
      line.addEventListener("pointerleave", () => clearTimeout(wait));
      line.addEventListener("focus", () => { if (line.matches(":focus-visible")) { stop(); choose(i, false); } });
      li.append(line);
      box.append(li);
      s.line = line;
    }
    if (from < rec.sentences.length) {
      const li = el("li"), more = el("button", "btn", `Show more of the ${rec.sentences.length.toLocaleString("en")} sentences`);
      li.className = "more";
      more.addEventListener("click", () => { li.remove(); add(); });
      li.append(more);
      box.append(li);
    }
  };
  add();
}

function facts() {
  const box = $("facts");
  box.replaceChildren();
  const part = (title, ...lines) => { const d = el("div"); if (title) d.append(el("h3", "", title)); d.append(...lines); box.append(d); };
  const stitch = (level) => el("span", "stitch " + level, LEVELS[level]);
  const end = (t) => (/[.!?]$/.test(t) ? t : t + ".");
  const upper = (t) => t[0].toUpperCase() + t.slice(1);
  for (const [n, bus] of rec.buses.entries()) {
    const many = rec.buses.length > 1 ? `Conversation ${n + 1}: ` : "";
    const first = el("p");
    first.append(stitch(bus.level));
    const wires = rec.wires.filter((w) => w.bus === n).length;
    const about = [first, el("p", "", `${wires === 1 ? "One wire fits" : wires + " wires fit"} the rules of ${bus.name}, at ${bus.speed}.`)];
    for (const r of bus.remarks) about.push(el("p", "", r));
    if (bus.damaged) about.push(el("p", "", `${bus.damaged} of ${bus.messages} messages arrived damaged.`));
    part(`${many}it is ${bus.name}`.replace(/^./, (c) => c.toUpperCase()), ...about);
    for (const t of bus.talkers) {
      const lines = [];
      if (t.chip) {
        const p = el("p");
        p.append(stitch(t.level));
        lines.push(p, el("p", "", upper(end(t.why))));
        if (t.also.length) lines.push(el("p", "", `It could also be: ${t.also.join(", ")}.`));
        const source = el("p", "quietly", "Described from the ");
        const link = el("a", "", t.source.title);
        if (/^https:\/\//.test(t.source.url)) { link.href = t.source.url; link.rel = "noreferrer"; link.target = "_blank"; }
        source.append(link, ` (${t.source.revision}).`);
        lines.push(source);
        if (t.note) lines.push(el("p", "quietly", t.note));
        part(`The chip at ${t.label.replace(/^the /, "")}: ${t.name}`.replace("The chip at SPI chip", "The chip").replace("The chip at serial talker", "The sender"), ...lines);
      } else {
        const p = el("p");
        p.append(stitch("unknown"));
        part(`${upper(t.label)}: nobody SNIFF knows`, p, el("p", "", upper(end(t.why))), el("p", "quietly", "SNIFF shows the bytes and makes nothing up."));
      }
    }
  }
  const rest = [];
  for (const w of rec.wires) if (w.bus === null && w.text) rest.push(el("p", "", `${upper(w.name)}: ${end(w.text)}`));
  if (rest.length) part("The other wires", ...rest);
  const notes = rec.remarks.filter((r, i) => !(rec.simulated && /simulated/.test(r)) && (rec.sentences.length || i));
  if (notes.length) part("Good to know", ...notes.map((r) => el("p", "", r)));
}

function caption(quick) {
  const s = rec.sentences[active], box = $("sentence"), box2 = $("caption"), picture = $("picture");
  box.classList.toggle("note", !s && !playing);
  box2.style.setProperty("--pour", s ? `var(--${soft(s)})` : "var(--sheet)");
  box.replaceChildren();
  $("reason").replaceChildren();
  picture.hidden = !(s && s.picture);
  if (!s) {
    box.textContent = playing ? "Listening…" : rec.sentences.length ? "Point at a sentence to see its pulses." : rec.remarks[0] || "";
    return;
  }
  const words = s.text.split(/(?<= )/);
  for (const [i, word] of words.entries()) {
    const span = el("span", "", word);
    box.append(span);
    if (!quick && !calm.matches && i < 24) span.animate([{ opacity: 0, transform: "translateY(-10px)" }, { opacity: 1, transform: "none" }], { duration: 260, delay: i * 26, easing: "cubic-bezier(0.22, 1, 0.36, 1)", fill: "backwards" });
  }
  $("reason").append(el("span", "stitch " + s.level, LEVELS[s.level]), s.why ? "  " + s.why : "");
  if (s.picture) paint(s, 1);
}

function paint(s, share) {
  const picture = $("picture"), rows = s.picture, dots = rows[0].length > 40 ? 1 : 0;
  picture.hidden = false;
  if (!dots) { picture.hidden = true; return; }
  picture.width = rows[0].length; picture.height = rows.length;
  const p = picture.getContext("2d"), drawn = share * rows.length / 8;
  p.fillStyle = "#ffe3b8";
  for (let y = 0; y < rows.length; y++) {
    const until = Math.min(1, Math.max(0, drawn - (y >> 3))) * rows[y].length; // this chip fills strips of eight rows, left to right
    for (let x = 0; x < until; x++) if (rows[y][x] === "1") p.fillRect(x, y, 1, 1);
  }
}

function choose(i, scroll = true) {
  if (i === active && !playing) { look(i); return; }
  if (active >= 0 && rec.sentences[active].line) rec.sentences[active].line.removeAttribute("aria-current");
  active = i;
  const s = rec.sentences[i];
  if (s && s.line) {
    s.line.setAttribute("aria-current", "true");
    const box = $("list");
    if (scroll && box.scrollHeight > box.clientHeight + 4) {
      const top = s.line.offsetTop - box.offsetTop, from = box.scrollTop;
      if (top < from || top > from + box.clientHeight - 70) box.scrollTo({ top: top - box.clientHeight / 3, behavior: calm.matches ? "auto" : "smooth" });
    }
  }
  light = 0;
  caption();
  if (!playing && s) look(i);
  wake();
}

function look(i) {
  const s = rec.sentences[i], span = Math.max(s.end - s.start, 6 * rec.bits);
  goal = { at: (s.start + s.end) / 2, span: Math.min(span / 0.62, rec.total * 1.02) };
  if (!cam || calm.matches) cam = { ...goal };
  wake();
}

// ------------------------------------------------------------- playing

function play(fresh) {
  if (!rec.sentences.length) return;
  if (fresh || spoken >= rec.sentences.length - 1) { at = Math.max(0, rec.sentences[0].start - 12 * rec.bits); spoken = -1; }
  else if (active >= 0) { at = rec.sentences[active].start; spoken = active - 1; }
  playing = true;
  active = -1;
  for (const [i, s] of rec.sentences.entries()) if (s.line) { s.line.classList.toggle("later", i > spoken); s.line.removeAttribute("aria-current"); }
  document.body.classList.add("playing");
  $("play").querySelector("span").textContent = "Pause";
  if (!cam) cam = { at, span: 160 * rec.bits };
  caption();
  wake();
}

function stop() {
  if (!playing) return;
  playing = false;
  document.body.classList.remove("playing");
  $("play").querySelector("span").textContent = "Play";
  for (const s of rec.sentences) if (s.line) s.line.classList.remove("later");
  if (active >= 0 && rec.sentences[active].picture) paint(rec.sentences[active], 1);
  wake();
}

function advance(dt) {
  const all = rec.sentences;
  let next = spoken + 1;
  const s = all[next];
  const inside = s && at >= s.start;
  const size = s ? s.end - s.start : 1;
  const seconds = inside ? Math.min(5.5, Math.max(1.1, size / rec.bits / 9 * 0.13)) : 0.55;
  const before = next ? all[next - 1].end : 0;
  at += dt * (inside ? size : Math.max((s ? s.start : rec.total) - before, 8 * rec.bits)) / seconds;
  if (inside && s.picture && at < s.end) {
    if (active !== next) choose(next);
    paint(s, (at - s.start) / size);
  }
  while (all[spoken + 1] && at >= all[spoken + 1].end) {
    spoken++;
    if (all[spoken].line) all[spoken].line.classList.remove("later");
    if (active !== spoken) choose(spoken);
    else if (all[spoken].picture) paint(all[spoken], 1);
  }
  const wide = Math.min(Math.max(size * 1.5, 60 * rec.bits), Math.max(width / 7 * rec.bits, size / 4));
  goal = { at: at + wide * 0.12, span: wide };
  if (spoken >= all.length - 1 && at > all[all.length - 1].end + 6 * rec.bits) { stop(); look(active); }
}

// ------------------------------------------------------------- drawing

function resize() {
  if (!rec) return;
  const ratio = Math.min(devicePixelRatio || 1, 2);
  width = canvas.clientWidth || innerWidth;
  const small = width < 760, lively = (w) => w.bus !== null || w.level === "unknown", busy = rec.wires.filter(lively).length || 1, quiet = rec.wires.length - busy;
  const room = innerWidth >= 900 ? Math.max(190, innerHeight * 0.27) : 230;
  const low = Math.max(20, Math.min(30, (room - busy * 40) / Math.max(quiet, 1)));
  const tall = Math.max(34, Math.min(small ? 52 : 72, (room - quiet * low) / busy));
  let y = 14;
  laneTop = rec.wires.map((w) => { const h = lively(w) ? tall : low, top = y; y += h; return { top, h, thin: !lively(w) }; });
  const sides = rec.sentences.some((s) => s.cells.some((c) => c[4])) ? 2 : 1;
  bytesTop = y + 4;
  height = y + 4 + sides * 26 + POUR;
  canvas.style.height = height + "px";
  canvas.width = width * ratio; canvas.height = height * ratio;
  pen.setTransform(ratio, 0, 0, ratio, 0, 0);
  map.width = map.clientWidth * ratio; map.height = 44 * ratio;
  mapPen.setTransform(ratio, 0, 0, ratio, 0, 0);
  for (const [i, f] of [...$("flags").children].entries()) { f.style.top = laneTop[i].top + laneTop[i].h / 2 + "px"; f.classList.toggle("thin", laneTop[i].thin); }
  wake();
}

function flags() {
  $("flags").replaceChildren(...rec.wires.map((w) => {
    const f = el("div", "flag");
    f.style.setProperty("--tape", w.bus === null ? "var(--wall-deep)" : `var(--${w.paint})`);
    f.style.setProperty("--on-tape", w.bus === null ? "var(--ink)" : w.paint === "mustard" ? "#3b2136" : document.documentElement.dataset.light === "evening" ? "#33202f" : "#fff8f0");
    const tape = el("span", "tape", w.short || w.name);
    tape.append(el("small", "", w.role));
    f.append(tape);
    f.title = w.name;
    return f;
  }));
}

const x = (sample) => (sample - cam.at) / cam.span * width + width / 2;
const sampleAt = (px) => (px - width / 2) / width * cam.span + cam.at;

function cord(w, lane, from, to, tint, thick) {
  // The path of one wire between two samples, with soft corners, like yarn laid on a table.
  const a = Math.max(from, sampleAt(-20)), b = Math.min(to, sampleAt(width + 20));
  if (b <= a) return;
  const pad = lane.thin ? 7 : lane.h * 0.24, high = lane.top + pad, low = lane.top + lane.h - pad;
  let i = firstAfter(w.edges, a);
  const end = firstAfter(w.edges, b), count = end - i;
  let level = (w.initial + i) & 1;
  pen.strokeStyle = color[tint]; pen.fillStyle = color[tint];
  pen.lineJoin = pen.lineCap = "round";
  const gap = count ? (x(b) - x(a)) / count : 99;
  if (gap < 3.6) { // too dense for single turns: a woven band
    const step = 5;
    pen.lineWidth = 2.2;
    pen.beginPath();
    for (let px = Math.max(0, x(a)); px < x(b); px += step) {
      const k = firstAfter(w.edges, sampleAt(px)), n = firstAfter(w.edges, sampleAt(px + step)) - k, now = (w.initial + k) & 1;
      if (n) { pen.moveTo(px, high); pen.lineTo(px, low); }
      else { const y = now ? high : low; pen.moveTo(px, y); pen.lineTo(px + step, y); }
    }
    pen.stroke();
    return;
  }
  let y = level ? high : low;
  pen.beginPath();
  pen.moveTo(x(a), y);
  let before = x(a);
  for (; i < end; i++) {
    const here = x(w.edges[i]), after = i + 1 < end ? x(w.edges[i + 1]) : x(b), to2 = y === high ? low : high;
    const r = Math.min(7, (here - before) / 2, (after - here) / 2, (low - high) / 2), d = Math.sign(to2 - y);
    pen.lineTo(here - r, y);
    pen.quadraticCurveTo(here, y, here, y + d * r);
    pen.lineTo(here, to2 - d * r);
    pen.quadraticCurveTo(here, to2, here + r, to2);
    y = to2; before = here;
  }
  pen.lineTo(x(b), y);
  pen.lineWidth = Math.max(1.8, Math.min(thick, w.gap / cam.span * width * 0.4));
  pen.stroke();
}

function draw() {
  pen.clearRect(0, 0, width, height);
  const focus = playing ? -1 : over >= 0 ? over : active;
  const s = rec.sentences[active];
  const pourFrom = bytesTop + (height - POUR - bytesTop) - 2;

  // Where the current sentence comes from.
  if (s) {
    const until = playing ? Math.min(s.end, Math.max(at, s.start)) : s.end;
    const a = Math.max(x(s.start) - 6, -30), b = Math.min(Math.max(x(until) + 6, a + 12), width + 30);
    const edge = parseFloat(getComputedStyle($("caption")).marginLeft), grow = ease(Math.min(light, 1));
    pen.fillStyle = color[soft(s)];
    pen.beginPath();
    const top = 4, left = a + (edge - a) * grow, right = b + (width - edge - b) * grow, bottom = pourFrom + (height - pourFrom) * grow;
    pen.moveTo(a, top + 14); pen.quadraticCurveTo(a, top, a + 14, top);
    pen.lineTo(b - 14, top); pen.quadraticCurveTo(b, top, b, top + 14);
    pen.lineTo(b, pourFrom);
    pen.bezierCurveTo(b, pourFrom + POUR * 0.6, right, bottom - POUR * 0.6, right, bottom + 1);
    pen.lineTo(left, bottom + 1);
    pen.bezierCurveTo(left, bottom - POUR * 0.6, a, pourFrom + POUR * 0.6, a, pourFrom);
    pen.closePath();
    pen.globalAlpha = playing ? Math.min(1, Math.max(0, (b + 10) / 160)) : 1;
    pen.fill();
    pen.globalAlpha = 1;
  }
  if (over >= 0 && over !== active && !playing) {
    const o = rec.sentences[over];
    pen.fillStyle = color["wall-deep"];
    pen.beginPath(); pen.roundRect(x(o.start) - 6, 4, x(o.end) - x(o.start) + 12, pourFrom - 8, 14); pen.fill();
  }

  for (const [i, w] of rec.wires.entries()) {
    const lane = laneTop[i], thick = lane.thin ? 3 : Math.min(6.5, lane.h * 0.11);
    if (w.bus === null) { pen.globalAlpha = 0.9; cord(w, lane, 0, rec.total, w.paint, thick); pen.globalAlpha = 1; continue; }
    if (playing) {
      pen.globalAlpha = 0.28; cord(w, lane, at, rec.total, w.paint, thick);
      pen.globalAlpha = 1; cord(w, lane, 0, at, w.paint, thick);
    } else if (focus >= 0) {
      const f = rec.sentences[focus];
      pen.globalAlpha = 0.3; cord(w, lane, 0, rec.total, w.paint, thick);
      pen.globalAlpha = 1;
      if (f.bus === w.bus) cord(w, lane, f.start - rec.bits * 0.4, f.end + rec.bits * 0.4, w.paint, thick);
    } else cord(w, lane, 0, rec.total, w.paint, thick);
  }
  pen.globalAlpha = 1;

  // The bytes, under their own pulses.
  const a = sampleAt(-60), b = sampleAt(width + 60);
  pen.font = '600 14px "Atkinson Mono", monospace';
  pen.textAlign = "center"; pen.textBaseline = "middle";
  const near = playing ? rec.sentences.slice(Math.max(0, spoken - 1), spoken + 2) : focus >= 0 ? [rec.sentences[focus]] : [];
  for (const one of near) for (const [from, to, value, sure, side, word] of one.cells) {
    if (to < a || from > b || playing && to > at) continue;
    const left = x(from), wide = x(to) - left;
    if (wide < 19) continue;
    const y = bytesTop + side * 26, wire = rec.wires.find((w) => w.bus === one.bus && w.short === (side ? "MISO" : "MOSI")) || rec.wires.find((w) => w.bus === one.bus && !["SCL", "SCK", "CS"].includes(w.short));
    pen.fillStyle = pen.strokeStyle = color[wire ? wire.paint : "teal"];
    pen.beginPath(); pen.roundRect(left + 1.5, y, wide - 3, 22, 7);
    if (word) { // the call at the start of an I2C message: which chip, and who will speak
      pen.lineWidth = 2; pen.stroke();
      pen.fillStyle = color.ink;
      const name = value.toString(16).toUpperCase().padStart(2, "0"), long = `${word} ${name}`;
      pen.fillText(pen.measureText(long).width < wide - 14 ? long : name, left + wide / 2, y + 11.5);
      continue;
    }
    if (sure) pen.fill(); else { pen.lineWidth = 2; pen.setLineDash([4, 4]); pen.stroke(); pen.setLineDash([]); }
    pen.fillStyle = sure ? (document.documentElement.dataset.light === "evening" ? "#33202f" : "#fff8f0") : color.ink;
    pen.fillText(sure ? value.toString(16).toUpperCase().padStart(2, "0") : "?", left + wide / 2, y + 11.5);
  }

  if (playing) { // the nose that follows the trail
    const px = x(at), end = pourFrom - 4;
    pen.strokeStyle = color.ink; pen.lineWidth = 2.5; pen.lineCap = "round";
    pen.beginPath(); pen.moveTo(px, 20); pen.lineTo(px, end); pen.stroke();
    pen.fillStyle = color.ink; pen.beginPath(); pen.moveTo(px, 1);
    pen.bezierCurveTo(px + 11, 1, px + 17, 4, px + 17, 9); pen.bezierCurveTo(px + 17, 15, px + 6, 22, px, 22);
    pen.bezierCurveTo(px - 6, 22, px - 17, 15, px - 17, 9); pen.bezierCurveTo(px - 17, 4, px - 11, 1, px, 1); pen.fill();
    pen.strokeStyle = color.wall; pen.lineWidth = 2; pen.beginPath(); pen.moveTo(px - 7, 6.5); pen.quadraticCurveTo(px, 4, px + 6, 6); pen.stroke();
  }
  drawMap();
}

const ease = (t) => 1 - Math.pow(1 - t, 3);

function drawMap() {
  const w = map.clientWidth, p = mapPen, mx = (v) => v / rec.total * w;
  p.clearRect(0, 0, w, 44);
  p.strokeStyle = color.idle; p.lineWidth = 3; p.lineCap = "round";
  p.beginPath(); p.moveTo(2, 22); p.lineTo(w - 2, 22); p.stroke();
  const left = Math.max(0, mx(sampleAt(0))), right = Math.min(w, mx(sampleAt(width)));
  p.fillStyle = color["wall-deep"];
  p.beginPath(); p.roundRect(left, 3, Math.max(right - left, 10), 38, 10); p.fill();
  p.beginPath(); p.moveTo(left + 4, 22); p.lineTo(Math.max(right, left + 10) - 4, 22); p.stroke();
  let end = -9;
  for (const [i, s] of rec.sentences.entries()) {
    const a = mx(s.start), b = Math.max(mx(s.end), a + 3);
    if (b < end && i !== active) continue;
    end = b;
    p.fillStyle = color[s.level === "unknown" ? "plum" : s.bus % 2 ? "berry" : "teal"];
    p.globalAlpha = playing ? (i <= spoken ? 1 : 0.35) : active < 0 || i === active ? 1 : 0.5;
    p.beginPath(); p.roundRect(a, i === active ? 10 : 15, b - a, i === active ? 24 : 14, 4); p.fill();
  }
  p.globalAlpha = 1;
}

function tick(now) {
  const dt = Math.min((now - last) / 1000, 0.05);
  last = now;
  let busy = playing;
  if (playing) advance(dt);
  if (goal) {
    const k = 1 - Math.exp(-dt / (playing ? 0.22 : 0.13));
    const da = goal.at - cam.at, ds = Math.log(goal.span / cam.span);
    if (Math.abs(da) > cam.span * 0.0004 || Math.abs(ds) > 0.001) { cam = { at: cam.at + da * k, span: cam.span * Math.exp(ds * k) }; busy = true; }
    else cam = { ...goal };
  }
  if (light < 1) { light = calm.matches ? 1 : light + dt / 0.38; busy = true; }
  draw();
  frame = busy ? requestAnimationFrame(tick) : 0;
}

function wake() {
  if (frame || !rec || !cam) return;
  last = performance.now();
  frame = requestAnimationFrame(tick);
}

// ------------------------------------------------------------- hands

function clampGoal(g) {
  const span = Math.min(Math.max(g.span, 6 * rec.bits), rec.total * 1.1);
  return { at: Math.min(Math.max(g.at, 0), rec.total), span };
}
function zoom(factor, px = width / 2) {
  stop();
  const g = goal || cam, keep = (px - width / 2) / width * g.span + g.at, span = Math.min(Math.max(g.span * factor, 6 * rec.bits), rec.total * 1.1);
  goal = clampGoal({ at: keep - (px - width / 2) / width * span, span });
  wake();
}
function under(px) {
  const t = sampleAt(px), slack = 6 / width * cam.span;
  let best = -1;
  rec.sentences.forEach((s, i) => { if (s.start - slack <= t && t <= s.end + slack && (best < 0 || s.end - s.start < rec.sentences[best].end - rec.sentences[best].start)) best = i; });
  return best;
}
let drag = null;
canvas.addEventListener("pointerdown", (e) => { if (!rec || !cam) return; drag = { x: e.offsetX, at: (goal || cam).at, moved: false }; canvas.setPointerCapture(e.pointerId); });
canvas.addEventListener("pointermove", (e) => {
  if (!rec || !cam) return;
  if (drag) {
    const d = e.offsetX - drag.x;
    if (Math.abs(d) > 4) { drag.moved = true; stop(); canvas.classList.add("dragging"); }
    if (drag.moved) { goal = clampGoal({ at: drag.at - d / width * cam.span, span: cam.span }); cam = { ...goal }; wake(); }
  } else if (!playing && e.pointerType === "mouse") {
    const i = under(e.offsetX);
    canvas.classList.toggle("over", i >= 0);
    if (i !== over) { over = i; wake(); }
  }
});
canvas.addEventListener("pointerup", (e) => {
  if (drag && !drag.moved) { const i = under(e.offsetX); stop(); if (i >= 0) choose(i); }
  drag = null; canvas.classList.remove("dragging");
});
canvas.addEventListener("pointercancel", () => { drag = null; canvas.classList.remove("dragging"); });
canvas.addEventListener("pointerleave", () => { if (over >= 0) { over = -1; wake(); } });
canvas.addEventListener("wheel", (e) => {
  if (!rec || !cam) return;
  if (e.ctrlKey) { e.preventDefault(); zoom(Math.exp(e.deltaY * 0.006), e.offsetX); }
  else if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) { e.preventDefault(); stop(); const g = goal || cam; goal = clampGoal({ at: g.at + e.deltaX / width * g.span, span: g.span }); wake(); }
}, { passive: false });
const jump = (e) => { stop(); goal = clampGoal({ at: e.offsetX / map.clientWidth * rec.total, span: cam.span }); wake(); };
map.addEventListener("pointerdown", (e) => { if (rec && cam) { map.setPointerCapture(e.pointerId); jump(e); } });
map.addEventListener("pointermove", (e) => { if (rec && cam && e.buttons) jump(e); });
canvas.addEventListener("keydown", (e) => {
  const n = rec ? rec.sentences.length : 0, step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (step && n) { e.preventDefault(); stop(); choose(Math.min(n - 1, Math.max(0, active + step))); }
  else if (e.key === "+" || e.key === "=") zoom(0.6);
  else if (e.key === "-") zoom(1.6);
  else if (e.key === " ") { e.preventDefault(); $("play").click(); }
});
$("in").addEventListener("click", () => zoom(0.55));
$("out").addEventListener("click", () => zoom(1.8));
$("play").addEventListener("click", () => {
  if (playing) { stop(); if (active < 0) choose(Math.max(spoken, 0)); else look(active); } else play(false);
});
$("light").addEventListener("click", () => setLight(document.documentElement.dataset.light === "evening" ? "day" : "evening"));
function setLight(value) { document.documentElement.dataset.light = value; colors(); if (rec) { flags(); resize(); } }
addEventListener("resize", resize);

// ------------------------------------------------------------- choosing a recording

const menu = $("menu"), pick = $("pick");
function openMenu(on) { menu.hidden = !on; pick.setAttribute("aria-expanded", on); if (on) (menu.querySelector("[aria-current=true]") || menu.querySelector("button")).focus(); }
pick.addEventListener("click", () => openMenu(menu.hidden));
document.addEventListener("pointerdown", (e) => { if (!menu.hidden && !e.target.closest(".choose")) openMenu(false); });
menu.addEventListener("keydown", (e) => {
  const all = [...menu.querySelectorAll("button")], i = all.indexOf(document.activeElement);
  if (e.key === "Escape") { openMenu(false); pick.focus(); }
  if (e.key === "ArrowDown") { e.preventDefault(); all[(i + 1) % all.length].focus(); }
  if (e.key === "ArrowUp") { e.preventDefault(); all[(i + all.length - 1) % all.length].focus(); }
});
function fillMenu(items, choose) {
  menu.replaceChildren(el("p", "", "Simulated recordings to try. None comes from a real device."));
  for (const item of items) {
    const b = el("button");
    b.dataset.title = item.title;
    b.append(el("strong", "", item.title), el("span", "", item.about));
    b.addEventListener("click", () => { openMenu(false); pick.focus(); choose(item); });
    menu.append(b);
  }
}

function tell(title, text, needsRate) {
  $("ask-title").textContent = title;
  $("ask-text").textContent = text;
  $("ask-label").hidden = $("ask-yes").hidden = !needsRate;
  $("ask-yes").type = needsRate ? "submit" : "button";
  $("ask").returnValue = "";
  $("ask").showModal();
}
async function fetchRecording(url, options, sentence) {
  document.body.setAttribute("aria-busy", "true");
  const before = $("picked").textContent;
  $("picked").textContent = "Reading…";
  try {
    const answer = await fetch(url, options), data = await answer.json();
    if (data.problem) { $("picked").textContent = before; return data; }
    show(prepare(data), sentence);
  } catch {
    $("picked").textContent = before;
    return { problem: "SNIFF does not answer. Is it still running in the terminal?" };
  } finally { document.body.removeAttribute("aria-busy"); }
}
let waiting = null;
async function send(file, rate) {
  const query = new URLSearchParams({ name: file.name });
  if (rate) query.set("rate", rate);
  const answer = await fetchRecording("/api/read?" + query, { method: "POST", body: file });
  if (answer) { waiting = file; tell(answer.needs_rate ? "How fast was it recorded?" : "This file could not be read", answer.problem, answer.needs_rate); }
}
$("ask").addEventListener("close", () => { if ($("ask").returnValue === "yes" && waiting) send(waiting, $("ask-rate").value.replace(/[^\d.]/g, "") || "0"); });

async function begin() {
  setLight("day");
  await document.fonts.ready;
  const [wanted, number] = location.hash.slice(1).split("/"), sentence = number ? Number(number) - 1 : -1; // page.html#weather/6
  const inside = $("recordings");
  if (inside) { // one single file, no server
    const all = JSON.parse(inside.textContent).map(prepare);
    if (all.length > 1) fillMenu(all, (d) => show(d)); else { pick.disabled = true; pick.querySelector("svg").remove(); }
    show(all.find((d) => wanted && d.id === wanted) || all[0], sentence);
    return;
  }
  $("open").hidden = false;
  $("open").addEventListener("click", () => $("file").click());
  $("file").addEventListener("change", (e) => { if (e.target.files[0]) send(e.target.files[0]); e.target.value = ""; });
  addEventListener("dragover", (e) => { e.preventDefault(); $("drop").hidden = false; });
  addEventListener("dragleave", (e) => { if (!e.relatedTarget) $("drop").hidden = true; });
  addEventListener("drop", (e) => { e.preventDefault(); $("drop").hidden = true; if (e.dataTransfer.files[0]) send(e.dataTransfer.files[0]); });
  const demos = await (await fetch("/api/demos")).json();
  const load = async (d, i) => { const p = await fetchRecording("/api/demo/" + d.id, undefined, i); if (p) tell("This did not work", p.problem); };
  fillMenu(demos, (d) => load(d));
  const opened = await fetch("/api/opened");
  if (opened.status === 200) show(prepare(await opened.json())); else await load(demos.find((d) => d.id === wanted) || demos[0], sentence);
}
begin();
