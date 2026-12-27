'use strict';

// Compare local contrast, independently of poses, times, input and HUD.
// Each sample votes for a rising edge, a falling edge, or neither.
const pairs = [];
for (let y = 43; y <= 207; y += 5) {
  for (let x = 12; x <= 238; x += 4) {
    const i = x + (y*13+x*7)%3;
    const j = y + (y*5+x*11)%4;
    pairs.push([i-3,j,i+3,j], [i,j-3,i,j+3]);
  }
}
const words = Math.ceil(pairs.length/16);
const size = (words+1)*4;

function camera([a,b], x, y) {
  const u = (x+.5-128)/128, v = (y+.5-120)/120;
  const terms = [1,u,v,u*v,u*u,v*v,u**3,u*u*v,u*v*v,v**3];
  const sum = coefs => coefs.reduce((s,q,i) => s+q*terms[i],0);
  return [Math.floor(sum(a)),Math.floor(sum(b))];
}

function sites(width, height, model) {
  const offsets = [];
  for (const pair of pairs) {
    for (let k = 0; k < 4; k += 2) {
      const x = pair[k], y = pair[k+1];
      const [u,v] = model ? camera(model, x, y) : [x,y];
      if (u<1 || v<1 || u>=width-1 || v>=height-1) throw new Error('camera outside picture');
      offsets.push(u+width*v);
    }
  }
  return Int32Array.from(offsets);
}

function smooth(data, pos, lut, width) {
  return 4*lut[data[pos]]+lut[data[pos-1]]+lut[data[pos+1]]
    + lut[data[pos-width]]+lut[data[pos+width]];
}

function fingerprint(data, offsets, width, lut, threshold) {
  const bits = new Uint32Array(words+1);
  let count = 0;
  for (let j = 0; j < offsets.length; j += 2) {
    const a = smooth(data, offsets[j], lut, width);
    const b = smooth(data, offsets[j+1], lut, width);
    if (Math.abs(a-b) < threshold*8) continue;
    bits[j>>>5] |= (a>b ? 2 : 1) << (j&31);
    count++;
  }
  bits[words] = count;
  return bits;
}

function pop(x) {
  x -= (x>>>1) & 0x55555555;
  x = (x & 0x33333333) + ((x>>>2) & 0x33333333);
  return (((x+(x>>>4)) & 0xf0f0f0f) * 0x1010101)>>>24;
}

function agreement(a,b) {
  const n = a[words]+b[words];
  if (n<28) return 0;
  let nmatch = 0;
  for (let k = 0; k < words; k++) nmatch += pop(a[k] & b[k]);
  return Math.round(20000*nmatch/n);
}

module.exports = {size, words, fingerprint, sites, agreement};
