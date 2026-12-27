'use strict';

// The full decoded picture is compared byte for byte, including both
// chroma planes. Panel statistics use only Y, without colour conversion.
const fs = require('node:fs');
const crypto = require('node:crypto');
const edges = require('./continuity_edges.js');
const [width, height, regions, model] = JSON.parse(process.argv[2]);
const sites = model && edges.sites(width, height, model);
const index = model && fs.openSync(process.argv[3], 'wx');
const parts = [];
const grey = Uint8Array.from({length:256}, (_,i)=>i);
const size = width * height + 2 * Math.ceil(width/2) * Math.ceil(height/2);
let previous = Buffer.alloc(size), frame = Buffer.alloc(size);

function read() {
  for (let i = 0; i < size;) {
    const n = fs.readSync(0, frame, i, size-i);
    if (!n && !i) return false;
    if (!n) throw new Error('incomplete decoded picture');
    i += n;
  }
  return true;
}

function motion([x, y, w, h]) {
  let sum = 0, changed = 0, largest = 0, high = 0, count = 0;
  for (let v = y; v < y+h; v++) {
    const base = v*width+x;
    for (let k = base; k < base+w; k++) {
      const diff = Math.abs(frame[k] - previous[k]);
      sum += diff;
      count += (diff > 0);
      changed += (diff >= 12);
      high += (diff >= 40);
      largest = Math.max(largest, diff);
    }
  }
  const mean = n => +(n/(w*h)).toFixed(7);
  return [mean(sum), mean(count), mean(changed), mean(high), largest];
}

const result = [];
while (read()) {
  const same = !!result.length && frame.equals(previous);
  const hash = crypto.createHash('sha256').update(frame).digest('hex');
  const values = result.length ? regions.map(motion) : [];
  result.push([hash, same, ...values]);
  if (sites) {
    const bits = edges.fingerprint(frame, sites, width, grey, 20);
    parts.push(Buffer.from(bits.buffer));
    if (parts.length===512) fs.writeFileSync(index, Buffer.concat(parts.splice(0)));
  }
  [frame, previous] = [previous, frame];
}
if (sites) {
  if (parts.length) fs.writeFileSync(index, Buffer.concat(parts));
  fs.closeSync(index);
}
process.stdout.write(JSON.stringify(result));
