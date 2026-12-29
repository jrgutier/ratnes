// Estimate a short effect from a noisy set of landings in this recording.
// The waveform is fitted on land only. Only the correlations in a different
// (underwater) scene leave this process. Input is mono s16le at 8 kHz.
"use strict";

const fs = require("fs");
const {anchors, first, last} = JSON.parse(process.argv[2]);
const bytes = fs.readFileSync(0);
const signal = new Float64Array(bytes.length >> 1);
for (let j = 1; j < signal.length; j++) {
  signal[j-1] = bytes.readInt16LE(2*j) - bytes.readInt16LE(2*j-2);
}

const size = 800, shift = 320, skip = 160;  // 100 ms, ±40 ms, 20 ms
const power = new Float64Array(signal.length + 1);
for (let j = 0; j < signal.length; ++j) power[j+1] = power[j] + signal[j]*signal[j];

function norm(j) {
  return Math.sqrt(Math.max(1, power[j+size] - power[j]));
}

function template(indices) {
  const out = new Float64Array(size);
  for (const j of indices) {
    const scale = 1/norm(j);
    for (let k = 0; k < size; ++k) out[k] += signal[j+k]*scale;
  }
  let sum = 0;
  for (const v of out) sum += v*v;
  const scale = 1 / Math.sqrt(Math.max(1e-16, sum));
  for (let k = 0; k < size; ++k) out[k] *= scale;
  return out;
}

function correlate(j, wave) {
  let total = 0;
  for (let k = 0; k < size; ++k) total += wave[k]*signal[j+k];
  return total/norm(j);
}

function align(i, wave) {
  let peak = -Infinity, at = i;
  for (let j = i-shift; j <= i+shift; ++j) {
    const score = correlate(j, wave);
    if (score > peak) {
      at = j;
      peak = score;
    }
  }
  return {at, offset: at-i, peak};
}

function median(values) {
  values.sort((a,b) => a-b);
  const n = values.length;
  return .5*(values[n >> 1] + values[(n-1) >> 1]);
}

function learn(indices) {
  // Start with a medoid under time shifts. Average aligned inliers,
  // reassigning after each pass to avoid smearing the attack.
  let best = -Infinity, wave;
  for (const i of indices) {
    const trial = template([i]);
    let sum = 0;
    for (const j of indices) sum += align(j, trial).peak;
    if (sum > best) {
      best = sum;
      wave = trial;
    }
  }
  let matches;
  for (let iter = 0; iter < 4; ++iter) {
    matches = indices.map(i => align(i, wave)).filter(m => m.peak > .33);
    if (matches.length < 6) return null;
    wave = template(matches.map(m => m.at));
  }
  // The held-out scene and these leave-one-out checks protect against
  // learning silence or a collection of unrelated, individually loud clips.
  const checks = matches.map(m => {
    const peers = matches.filter(p => p !== m).map(p => p.at);
    return correlate(m.at, template(peers));
  });
  const support = checks.filter(v => v >= .32).length;
  if (support < 6) return null;
  return {wave, support, lag: median(matches.map(m => m.offset)), strength: median(checks)};
}

function scan() {
  // Some transfers have a shorter audio track than the picture stream.
  if (first >= signal.length) return {reason: "audio ends before swimming"};
  const indices = anchors.map(j => j+skip).filter(j => j >= shift && j+size+shift <= first);
  if (indices.length < 8) return {reason: "too few earlier landings"};
  const kernel = learn(indices);
  if (!kernel) return {reason: "no recurring landing sound"};
  const {wave, support, lag, strength} = kernel;
  const threshold = Math.max(.30, .4*strength);
  const peaks = [];
  const start = Math.max(0, first+skip+Math.round(lag));
  const end = Math.min(signal.length-size, last+skip+Math.round(lag));
  for (let j = start; j <= end; j++) {
    const v = correlate(j, wave);
    if (v >= threshold) peaks.push([j, v]);
  }
  peaks.sort((a,b) => b[1]-a[1]);
  const picked = [];
  for (const [j,v] of peaks) {
    const at = j-skip-lag;
    if (picked.every(p => Math.abs(p[0]-at) > 360)) picked.push([at, +v.toFixed(5)]);
    if (picked.length > 200) return {reason: "too many possible strokes"};
  }
  return {support, lag, strength: +strength.toFixed(5), threshold: +threshold.toFixed(5),
          peaks: picked.sort((a,b) => a[0]-b[0])};
}

process.stdout.write(JSON.stringify(scan()));
