'use strict';

// Compare a 16x16 patch with the median appearance of the same pose on
// other pictures in this recording. Normalized colour correlation cancels
// a uniform change in brightness or gain. No cartridge pixels are needed.
const fs = require('node:fs');
const width = 36, height = 44, stride = 3*width;
const bytes = height*stride;
const centerX = (width-16)/2, centerY = (height-16)/2;

function reference(data, records) {
  if (records.length < 5) return;
  const ref = new Float64Array(16*16*3);
  const sums = [0, 0, 0];
  for (let y = 0, i = 0; y < 16; y++) {
    for (let x = 0; x < 48; x++, i++) {
      const pos = (centerY+y)*stride + 3*centerX + x;
      const values = records.map(k => data[k*bytes+pos]).sort((a,b) => a-b);
      ref[i] = values[values.length >> 1];
      sums[x%3] += ref[i];
    }
  }
  let norm = 0;
  for (let j = 0; j < ref.length; j++) {
    ref[j] -= sums[j%3]/256;
    norm += ref[j]*ref[j];
  }
  if (norm < 10000) return;
  return ref.map(v => v/Math.sqrt(norm));
}

function correlate(data, ref, start) {
  let a = 0, b = 0, c = 0, sq = 0, dot = 0;
  for (let y = 0, j = 0; y < 16; y++, start += stride) {
    for (let x = 0; x < 48; x += 3) {
      const r = data[start+x], g = data[start+x+1], z = data[start+x+2];
      a += r; b += g; c += z;
      sq += r*r+g*g+z*z;
      dot += r*ref[j]+g*ref[j+1]+z*ref[j+2];
      j += 3;
    }
  }
  return dot / Math.sqrt(Math.max(10000, sq-(a*a+b*b+c*c)/256));
}

function locate(data, k, ref) {
  let best = -1, bx, by, prior;
  for (let y = -centerY; y <= centerY; y++) {
    for (let x = -centerX; x <= centerX; x++) {
      const offset = k*bytes+(y+centerY)*stride+3*(x+centerX);
      const value = correlate(data, ref, offset);
      if (!x && !y) prior = value;
      if (value > best) { best = value; bx = x; by = y; }
    }
  }
  return [bx, by, +best.toFixed(4), +prior.toFixed(4)];
}

function measure(data, labels) {
  if (data.length !== labels.length*bytes) throw Error('incomplete pose samples');
  const bank = new Map(), results = labels.map(() => null);
  for (const [k, [label, fold]] of labels.entries()) {
    if (!bank.has(label)) bank.set(label, [[], []]);
    bank.get(label)[fold].push(k);
  }
  for (const groups of bank.values()) {
    for (const fold of [0, 1]) {
      const ref = reference(data, groups[1-fold]);
      if (ref) for (const k of groups[fold]) results[k] = locate(data, k, ref);
    }
  }
  return results;
}

if (require.main === module) {
  const labels = JSON.parse(fs.readFileSync(process.argv[2]));
  process.stdout.write(JSON.stringify(measure(fs.readFileSync(process.argv[3]), labels)));
}
module.exports = {measure};
