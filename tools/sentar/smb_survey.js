'use strict';

// Quantify screen transitions away from the HUD, and tile phase where the
// field has a repeated floor. Leave the raw signature for later alignment.
function survey(rgb) {
  let high = 0, sky = 0, count = 0, lit = 0;
  for (let y = 40; y < 220; y += 4) {
    for (let x = 18; x < 234; x += 4) {
      let k = 3*(256*y+x), r = rgb[k], g = rgb[k+1], b = rgb[k+2];
      if (b > 100 && b-r > 32 && b+20 >= g) sky++;
      if (Math.max(r,g,b) > 71) lit++;
      if (Math.max(r,g,b) > 135) high++;
      count++;
    }
  }
  const floor = Buffer.alloc(256);
  for (let y = 0; y < 16; y++) {
    for (let x = 0; x < 16; x++) {
      let sum = 0, k = 3*(256*(y+208)+25+x);
      for (let j = 0; j < 12; j++, k += 48) sum += rgb[k]+rgb[k+1]+rgb[k+2];
      floor[16*y+x] = Math.round(sum/36);
    }
  }
  const light = [lit, sky, high].map(x => Math.round(1000*x/count));
  return {light, floor: floor.toString('base64')};
}

function kernel(mask, flip, values) {
  const template = Float64Array.from(mask, (_, i) => values[mask[flip ? i^15 : i]]);
  const mean = template.reduce((a,b) => a+b, 0) / 256;
  const len = Math.sqrt(template.reduce((a,b) => a + (b-mean)**2, 0));
  return template.map(v => (v-mean)/len);
}

// The silhouette contrasts with the sky in blue, the eye with the body in
// red. Keep signed orientation evidence and the residual Y for inspection.
// This is deliberately a search of the launcher heights, not all enemies.
function bullets(tile) {
  const dark = [0, 1].map(f => kernel(tile, f, [1, 0, .28, 0]));
  const eye = [0, 1].map(f => kernel(tile, f, [.36, 0, 1, 0]));
  function test(rgb, offset) {
    let red = 0, blue = 0, redFlip = 0, blueFlip = 0;
    let sum = 0, sq = 0, redSum = 0, redSq = 0;
    for (let j = 0, i = 0; j < 16; j++, offset += 720) {
      for (let x = 0; x < 16; x++, i++, offset += 3) {
        const b = rgb[offset+2], r = rgb[offset];
        red += r*eye[0][i];
        redFlip += r*eye[1][i];
        blue += b*dark[0][i];
        blueFlip += b*dark[1][i];
        sum += b;
        sq += b*b;
        redSum += r;
        redSq += r*r;
      }
    }
    const sx = Math.sqrt(Math.max(256*160, sq - sum*sum/256));
    const sy = Math.sqrt(Math.max(256*64, redSq - redSum*redSum/256));
    const a = .78*blue/sx + .22*red/sy;
    const b = .78*blueFlip/sx + .22*redFlip/sy;
    return [Math.round(Math.max(a,b)*1000), Math.round(1000*(a-b))];
  }
  return rgb => {
    const found = [];
    for (let y = 112; y <= 192; y += 16) {
      for (let x = 7; x < 233; x++) {
        const center = 3*((y+9)*256+x+7)+2;
        if (rgb[center] > 137 && rgb[center+3] > 137) continue;
        const top = 3*((y+1)*256+x)+2;
        if (rgb[top+12] < 87 && rgb[top+33] < 87 && rgb[top-768+12] < 87) continue;
        for (let dy = -2; dy <= 2; dy++) {
          const [q, face] = test(rgb, 3*((y+dy)*256+x));
          if (q >= 495) found.push([x, y, q, face, dy]);
        }
      }
    }
    const peaks = [];
    for (const p of found.sort((a,b) => b[2]-a[2])) {
      if (!peaks.some(a => a[1] === p[1] && Math.abs(a[0]-p[0]) < 9)) peaks.push(p);
      if (peaks.length === 6) break;
    }
    return peaks;
  };
}
module.exports = {survey, bullets};
