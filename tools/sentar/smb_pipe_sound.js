// Reciprocal delays between similar sounds near different scene changes.
// Read 8 kHz mono s16le. Absolute time within the effect is arbitrary.
"use strict";

const fs = require("fs");
const radius = 1280, guard = 52; // ±160 ms search, 6.5 ms peak separation.
const windows = [[0,800], [-120,960], [80,1000], [160,880], [-240,1040]];

function match(x, power, a, b, n) {
  const energy = power[a+n]-power[a];
  if (energy < 1) return;
  const values = new Float64Array(2*radius+1);
  let best = -1, peak = 0;
  for (let dt = -radius; dt <= radius; ++dt) {
    const j = b+dt;
    const scale = Math.sqrt(energy * Math.max(1, power[j+n]-power[j]));
    let total = 0;
    for (let k = 0; k < n; ++k) total += x[a+k] * x[j+k];
    const score = values[dt+radius] = total / scale;
    if (score > best) { best = score; peak = dt; }
  }
  if (best < .33) return;
  for (let dt = -radius; dt <= radius; ++dt) {
    if (Math.abs(dt-peak) > guard && values[dt+radius] > best-.045) return;
  }
  return [peak, best];
}

function pairs(pcm, centers) {
  if (centers.length > 16 || pcm.length % 2) throw Error("bad pipe sound survey");
  const x = new Float64Array(pcm.length / 2);
  const power = new Float64Array(x.length+1);
  for (let i = 0; i+1 < x.length; ++i) {
    x[i] = pcm.readInt16LE(i*2+2)-pcm.readInt16LE(i*2);
    power[i+1] = power[i]+x[i]*x[i];
  }
  const links = [];
  for (let i = 0; i < centers.length; ++i) {
    for (let j = i+1; j < centers.length; ++j) {
      const a = centers[i], b = centers[j];
      if (b-a < 2*radius+1600 || a < radius+240 || b+radius+1200 >= x.length) continue;
      const votes = [];
      for (const [shift, n] of windows) {
        const forward = match(x, power, a+shift, b+shift, n);
        if (!forward) continue;
        const back = match(x, power, b+shift, a+shift, n);
        if (!back || Math.abs(forward[0]+back[0]) > 14) continue;
        votes.push([b-a+.5*(forward[0]-back[0]), Math.min(forward[1], back[1])]);
      }
      if (votes.length >= 2) links.push([i, j, votes]);
    }
  }
  return links;
}

if (require.main === module) {
  const points = JSON.parse(process.argv[2]);
  process.stdout.write(JSON.stringify(pairs(fs.readFileSync(0), points)));
}
module.exports = {pairs};
