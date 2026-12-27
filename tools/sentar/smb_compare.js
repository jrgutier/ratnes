'use strict';

// Register sampled colours in the play field. The fitted colours and
// translation are constant throughout one scene. No HUD or input data here.
const fs = require('node:fs');
const {inflateSync} = require('node:zlib');
const {points} = require('./smb_sample.js');
const unpack = data => inflateSync(Buffer.from(data, 'base64'));
const request = JSON.parse(fs.readFileSync(process.argv[2]));
const {video, palette, scenes, nominal, radius} = request;
const samples = fs.readFileSync(process.argv[3]);
const stride = 3*points.length, count = nominal.length;
if (count*stride !== samples.length) throw new Error('incomplete RGB measurements');
const measured = i => samples.subarray(i*stride, (i+1)*stride);
const original = unpack(palette);
const pictures = new Map();

function picture(j) {
  if (!pictures.has(j)) {
    const frame = unpack(video[j]);
    if (frame.length !== 256*240) throw new Error('incomplete replay screen');
    pictures.set(j, frame);
    if (pictures.size > 72) pictures.delete(pictures.keys().next().value);
  }
  return pictures.get(j);
}

// Estimate component medians from flat patches. Ignore rare colour codes.
function colours(indices) {
  const hist = new Uint32Array(64*3*256);
  const freq = new Uint32Array(64);
  for (const i of indices) {
    const frame = picture(Math.round(nominal[i])), obs = measured(i);
    for (let k = 0; k < points.length; k++) {
      const a = points[k], p = frame[a];
      if (frame[a-1] !== p || frame[a+1] !== p || frame[a-256] !== p || frame[a+256] !== p) continue;
      freq[p]++;
      for (let c = 0; c < 3; c++) hist[(3*p+c)*256 + obs[3*k+c]]++;
    }
  }
  const rgb = Uint8Array.from(original.subarray(0,192), u => .8*u+4);
  for (let i = 0; i < 192; i++) {
    let need = freq[Math.floor(i/3)] / 2;
    if (need < 15) continue;
    for (let v = 0; v < 256; v++) {
      need -= hist[256*i+v];
      if (need <= 0) {
        rgb[i] = v;
        break;
      }
    }
  }
  return rgb;
}

function weights(x, y) {
  // Account for neighbouring pixels in a soft or slightly offset image.
  const kernel = new Map();
  for (let v = -2; v <= 2; v++) {
    for (let u = -2; u <= 2; u++) {
      const w = Math.exp(-.5*((u+x)**2/.68**2 + (v+y)**2/.6**2));
      kernel.set(u+v*256, w);
    }
  }
  const selected = [...kernel].filter(([,w]) => w > .042);
  const scale = 1 / selected.reduce((n,[,w]) => n+w, 0);
  return [Int32Array.from(selected, p => p[0]), Float32Array.from(selected, p => p[1]*scale)];
}

function project(frame, rgb, kernel, step=1) {
  const [off, weight] = kernel, v = new Uint8Array(stride);
  for (let k = 0; k < points.length; k += step) {
    const p = points[k];
    let a = .5, b = .5, c = .5;
    for (let i = 0; i < off.length; i++) {
      const w = weight[i], j = frame[p+off[i]]*3;
      a += w * rgb[j];
      b += w * rgb[j+1];
      c += w * rgb[j+2];
    }
    v[3*k] = a;
    v[3*k+1] = b;
    v[3*k+2] = c;
  }
  return v;
}

function loss(a, b, step=1) {
  let sum = 0;
  for (let i = 0; i < a.length; i += 3*step) {
    const err = Math.abs(a[i]-b[i]) + Math.abs(a[i+1]-b[i+1]) + Math.abs(a[i+2]-b[i+2]);
    sum += Math.min(err, 320);
  }
  return sum;
}

function fit(indices, rgb, initial) {
  const examples = indices.filter((_,k) => k%2 === 0).map(i => {
    const c = Math.round(nominal[i]);
    const frames = [];
    for (let j = c-3; j <= c+3; j++) {
      if (j >= 0 && j < video.length) frames.push(picture(j));
    }
    return [measured(i), frames];
  });
  let score = Infinity, best = initial;
  for (const grid of [.65, .3, .15]) {
    const center = best;
    for (let y = -1; y <= 1; y++) for (let x = -1; x <= 1; x++) {
      const dx = center[0] + x*grid, dy = center[1] + y*grid;
      const kernel = weights(dx, dy);
      let error = 0;
      for (const [obs, frames] of examples) {
        let q = Infinity;
        for (const frame of frames) q = Math.min(q, loss(obs, project(frame, rgb, kernel, 13), 13));
        error += q;
      }
      if (error < score) {
        best = [dx, dy];
        score = error;
      }
    }
  }
  return best.map(x => +x.toFixed(3));
}

function openings(rgb, kernel, a, b) {
  const table = [];
  for (const candidate of request.titles || []) {
    const {delay, first, video, sha256} = candidate;
    let error = 0, seen = 0;
    const cache = new Map();
    for (let i = a; i <= b; i++) {
      const t = Math.round(nominal[i])-first, observed = measured(i);
      let best = Infinity;
      for (let j = t-4; j <= t+4; j++) {
        if (j < 0 || j >= video.length) continue;
        if (!cache.has(j)) cache.set(j, project(unpack(video[j]), rgb, kernel));
        best = Math.min(best, loss(observed, cache.get(j)));
      }
      if (Number.isFinite(best)) {
        error += best;
        seen++;
      }
      cache.delete(t-7);
    }
    if (seen === b-a+1) table.push({delay, sha256, error, seen});
  }
  return table;
}

function profile({span: [a,b], offsets}) {
  const indices = [];
  for (let i = a; i <= b; i += Math.ceil((b-a+1)/24)) {
    if (nominal[i] >= 0 && nominal[i] < video.length-.5) indices.push(i);
  }
  const rgb = colours(indices);
  const shift = fit(indices, rgb, offsets);
  const kernel = weights(...shift);
  if (g === 0 && request.titles) ranking = openings(rgb, kernel, a, b);
  const cache = new Map();
  function render(j) {
    if (!cache.has(j)) {
      if (cache.size > 72) cache.delete(cache.keys().next().value);
      cache.set(j, project(picture(j), rgb, kernel));
    }
    return cache.get(j);
  }
  return {shift, render};
}

const rows = [], shifts = [];
let ranking = [];
let g = -1, current;
for (let i = 0; i < count; i++) {
  if (g < 0 || (g+1 < scenes.length && i >= scenes[g+1].span[0])) {
    g++;
    current = profile(scenes[g]);
    shifts.push(current.shift);
  }
  const obs = measured(i), center = Math.round(nominal[i]);
  const root = Math.max(1, center-radius);
  const scores = [];
  for (let j = root; j <= center+radius && j < video.length; j++) {
    scores.push(loss(obs, current.render(j)));
  }
  rows.push({root, scores});
}
fs.writeFileSync(1, JSON.stringify({rows, shifts, pixels: points.length, ranking}));
