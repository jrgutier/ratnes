'use strict';

// Sparse colour samples exclude the status bar and outside edges. Use the
// same staggered lattice on the rectified recording and the Ratnes output.
const cells = [];
for (let y = 41; y < 221; y += 3) {
  for (let x = 16; x < 236; x += 3) {
    cells.push((y + (x*37+y*11)%5%3)*256 + x + (y*47+x*7)%5%3);
  }
}
const points = Int32Array.from(cells);

function sample(rgb) {
  const buf = Buffer.alloc(points.length*3);
  for (let i = 0, k = 0; i < points.length; i++) {
    const j = 3*points[i];
    buf[k++] = rgb[j];
    buf[k++] = rgb[j+1];
    buf[k++] = rgb[j+2];
  }
  return buf;
}
module.exports = {points, sample};
