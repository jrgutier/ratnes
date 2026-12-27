// Calibrate a fixed screen from the first visible 400 in 1-1 and the ROM.
// The empty sky in the middle of the picture makes unconstrained high-order
// fits unstable. Start with the HUD, clouds and hills, then refine on texture.
'use strict';

const fs = require('node:fs');

function bounds(hist) {
  let high = 0, start = 0, end = hist.length;
  for (const z of hist) high = Math.max(high, z);
  while (start < end && hist[start] < .12 * high) start++;
  while (end > start && hist[end - 1] < .12 * high) end--;
  return [start, end];
}

function sky(data, w, h) {
  const bits = new Uint8Array(w * h), queue = new Int32Array(w * h);
  for (let i = 0; i < bits.length; i++) {
    const r = data[3*i], g = data[3*i+1], b = data[3*i+2];
    // Include white glare inside the sky.
    bits[i] = b > 82 && b + 18 >= g && b + 7 >= r && (b > r + 20 || b > 190);
  }
  let best, area = 0;
  for (let i = 0; i < bits.length; i++) {
    if (!bits[i]) continue;
    let n = 1;
    queue[0] = i;
    bits[i] = 0;
    for (let k = 0; k < n; k++) {
      const p = queue[k];
      if (p % w && bits[p-1]) { bits[p-1] = 0; queue[n++] = p-1; }
      if ((p+1) % w && bits[p+1]) { bits[p+1] = 0; queue[n++] = p+1; }
      if (bits[p-w]) { bits[p-w] = 0; queue[n++] = p-w; }
      if (bits[p+w]) { bits[p+w] = 0; queue[n++] = p+w; }
    }
    if (n <= area) continue;
    area = n;
    const cols = new Int32Array(w), rows = new Int32Array(h);
    for (let k = 0; k < n; k++) {
      const p = queue[k];
      cols[p % w]++;
      rows[Math.floor(p / w)]++;
    }
    best = [...bounds(cols), ...bounds(rows)];
  }
  if (area < 256 * 90) throw new Error('No 1-1 sky region. Start at the first 400 or supply a crop.');
  return best;
}

function terms(x, y) {
  const a = (x - 128) / 128, b = (y - 120) / 120;
  return [1, a, b, a*b, a*a, b*b, a*a*a, a*a*b, a*b*b, b*b*b];
}

function project(model, x, y) {
  const t = terms(x, y);
  return model.map(axis => axis.reduce((sum, v, i) => sum + v*t[i], 0));
}

function solve(A, B) {
  for (let i = 0; i < A.length; i++) {
    const s = A[i][i];
    if (Math.abs(s) < 1e-11) throw new Error('degenerate screen landmarks');
    for (let j = i; j < A.length; j++) A[i][j] /= s;
    B[i] /= s;
    for (let k = 0; k < A.length; k++) {
      if (k === i) continue;
      const z = A[k][i];
      for (let j = i; j < A.length; j++) A[k][j] -= z * A[i][j];
      B[k] -= z * B[i];
    }
  }
  return B;
}

function fit(rows, axis, ridge, model) {
  const A = Array.from({length: 10}, () => Array(10).fill(0)), B = Array(10).fill(0);
  for (const row of rows) {
    const t = terms(row[0], row[1]), w = row[4] ** 3;
    for (let i = 0; i < 10; i++) {
      B[i] += w * t[i] * row[axis + 2];
      for (let j = 0; j < 10; j++) A[i][j] += w * t[i] * t[j];
    }
  }
  // Prefer a smooth distortion with similar relative curvature on both axes.
  for (let i = 3; i < 10; i++) A[i][i] += ridge;
  for (const j of axis ? [6, 8] : [7, 9]) A[j][j] += 1;
  if (axis) {
    A[9][9] += .65;
    B[9] += .65 * model[0][6] * model[1][2] / model[0][1];
  }
  return solve(A, B);
}

function refine(model, pairs, ridge, radius) {
  for (let i = 0; i < 6; i++) {
    if (pairs.length < 7) throw new Error('Too few matching 1-1 features. Try a crop.');
    model = [fit(pairs, 0, ridge, model), fit(pairs, 1, ridge, model)];
    const r = radius * (1 + 3 * (1 - i/5));
    pairs = pairs.filter(([x, y, u, v]) => {
      const [a, b] = project(model, x, y);
      return Math.hypot(u - a, v - b) < r;
    });
  }
  return {model, pairs};
}

function smooth(plane, w) {
  const out = new Float32Array(plane.length);
  for (let i = w+1; i < plane.length-w-1; i++) {
    const sides = plane[i+1] + plane[i-1] + plane[i+w] + plane[i-w];
    const corners = plane[i-w-1] + plane[i-w+1] + plane[i+w+1] + plane[i+w-1];
    out[i] = (4*plane[i] + 2*sides + corners) / 16;
  }
  return out;
}

function channels(rgb) {
  const n = rgb.length/3;
  const a = new Float32Array(n), b = new Float32Array(n), c = new Float32Array(n);
  for (let j = 0; j < n; j++) {
    const r = rgb[3*j], g = rgb[3*j+1], z = rgb[3*j+2];
    a[j] = .62*r + .28*g + .1*z;
    b[j] = z - r;
    c[j] = g - r;
  }
  return [a, b, c];
}

function correlation(template, target, locations, indices) {
  const channels = [], n = indices.length;
  for (let c = 0; c < 3; c++) {
    const t = locations.map(k => template[c][k]);
    const avg = t.reduce((a, b) => a + b, 0) / n;
    const scale = Math.sqrt(t.reduce((a, b) => a + (b-avg)**2, 0));
    if (scale / Math.sqrt(n) < 19) continue;
    channels.push([target[c], Float64Array.from(t, v => (v-avg) / scale), c === 0 ? 1 : .45]);
  }
  if (!channels.length) return null;
  return offset => {
    let score = 0, total = 0;
    for (const [plane, values, weight] of channels) {
      let dot = 0, ss = 0, sum = 0;
      for (let k = 0; k < n; k++) {
        const v = plane[indices[k] + offset] || 0;
        dot += v * values[k];
        sum += v;
        ss += v*v;
      }
      score += weight * dot / Math.sqrt(Math.max(ss - sum*sum/n, 20*n));
      total += weight;
    }
    return score / total;
  };
}

function patch(model, scene, x, y, size) {
  const positions = [], indices = [], {w, h} = scene;
  for (let j = Math.max(y-size, 15); j < Math.min(y+size, 221); j++) {
    for (let i = Math.max(x-size, 6); i < Math.min(x+size, 243); i++) {
      const [u, v] = project(model, i+.5, j+.5);
      if (u < 2 || u > w-3 || v < 2 || v > h-3) continue;
      positions.push(i + 256*j);
      indices.push(Math.floor(u) + w*Math.floor(v));
    }
  }
  if (positions.length < 130) return null;
  return correlation(scene.template, scene.target, positions, Int32Array.from(indices));
}

function landmark(model, scene, x, y, size, radius, step, floor) {
  const score = patch(model, scene, x, y, size);
  if (!score) return null;
  let best = -Infinity, u, v;
  function seek(i, j) {
    const q = score(i + j*scene.w) - .012 * Math.hypot(i, j) / radius;
    if (q > best) { best = q; u = i; v = j; }
  }
  for (let j = -radius; j <= radius; j += step) {
    for (let i = -radius; i <= radius; i += step) seek(i, j);
  }
  if (step > 1) {
    const sx = u, sy = v;
    for (let j = 1-step; j < step; j++) {
      for (let i = 1-step; i < step; i++) seek(sx+i, sy+j);
    }
  }
  if (best < floor) return null;
  const [a, b] = project(model, x, y);
  return [x, y, a+u, b+v, best];
}

function adjust(model, scene, size, range, gap, threshold, ridge) {
  const list = [], radius = Math.ceil(range * scene.scale);
  const step = Math.max(1, Math.round(radius/8));
  for (let y = 21; y <= 219; y += gap) {
    for (let x = 14; x <= 242; x += gap) {
      const p = landmark(model, scene, x, y, size, radius, step, threshold);
      if (p) list.push(p);
    }
  }
  return refine(model, list, ridge, .67 * scene.scale);
}

function calibrate(ref, src, w, h) {
  if (ref.length !== 256*240*3 || src.length !== w*h*3) throw new Error('missing camera pixels');
  const [a, b, c, d] = sky(src, w, h);
  const scale = Math.max(1, Math.round((b-a)/256));
  const scene = {w, h, scale, template: channels(ref), target: channels(src).map(p => smooth(p, w))};
  const sy = (d-c)/208;
  const initial = [[(a+b)/2, (b-a)/2, 0, 0, 0, 0, 0, 0, 0, 0],
                   [c+120*sy, 0, 120*sy, 0, 0, 0, 0, 0, 0, 0]];
  const anchors = [[35,24], [57,24], [98,24], [111,24], [153,24], [166,24], [215,24],
                   [224,24], [149,60], [27,185], [218,195]];
  const points = anchors.map(([x,y]) => landmark(initial, scene, x, y, 13, 15*scale, scale, .37));
  let fit = refine(initial, points.filter(Boolean), .07, 2*scale);
  for (const stage of [[13,6,11,.46,.016], [10,3,9,.49,.02], [9,1.5,7,.49,.02], [8,1,5,.5,.02]]) {
    fit = adjust(fit.model, scene, ...stage);
  }
  const {model, pairs} = fit;
  const corner = (x, y) => pairs.filter(p => (p[0] < 128) === x && (p[1] < 120) === y).length;
  const quadrants = [corner(true,true), corner(false,true), corner(true,false), corner(false,false)];
  if (pairs.length < 60 || Math.min(...quadrants) < 4 ||
      !(model[0][1] > (b-a)*.35 && model[0][1] < (b-a)*.7 &&
        model[1][2] > (d-c)*.4 && model[1][2] < (d-c)*.8)) {
    throw new Error('Inconsistent screen geometry. Use a crop, corners or a calibration.');
  }
  const box = [Math.max(0, a-5*scale), Math.max(0, c-5*scale),
               Math.min(w, b+5*scale), Math.min(h, Math.ceil(d+45*sy))];
  return {crt: {model, box}, sky: [a, c, b, d], quadrants};
}

if (require.main === module) {
  const [w, h] = process.argv.slice(2).map(Number);
  const buf = fs.readFileSync(0), split = 256*240*3;
  const result = calibrate(buf.subarray(0, split), buf.subarray(split), w, h);
  process.stdout.write(JSON.stringify(result));
}
module.exports = {calibrate, sky};
