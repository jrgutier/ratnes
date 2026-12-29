// Streaming detector for rectified SMB recordings. No replay or controls.
// The per-pixel loops run in Node to keep the Python host dependency-free.
'use strict';

const fs = require('node:fs');
const Hud = require('./smb_hud.js');
const {survey, bullets, swimming} = require('./smb_survey.js');
const {sample} = require('./smb_sample.js');
const {poses, glyphs, windows, origin, frames, projectile} = JSON.parse(fs.readFileSync(process.argv[2]));
const launchers = projectile && bullets(projectile);
const hud = new Hud(glyphs);
const N = 256 * 240;
const data = Buffer.alloc(3 * N);
const previous = Buffer.alloc(3 * N);
const sites = points => Int32Array.from(points, k => (k >> 4) * 256 + (k & 15));
const bank = poses.map(([flip, red, green, skin]) => ({flip, r: sites(red), g: sites(green), s: sites(skin)}));
const clip = x => Math.max(0, Math.min(1, x));
const plane = () => new Float32Array(N);
const red = plane(), skin = plane(), green = plane(), warm = plane();
const R = plane(), S = plane(), G = plane(), W = plane();

// Relative color scores tolerate some changes in gain and black level.
function colors() {
  for (let i = 0, k = 0; i < N; i++, k += 3) {
    const r = data[k], g = data[k+1], b = data[k+2], hi = Math.max(r, g);
    const w = clip((hi-b-2) / (hi*.55+8)) * clip((hi-23)/30);
    warm[i] = w;
    red[i] = clip((r-g-3) / (.5*r+9)) * w;
    skin[i] = w * clip((g-.27*r) / (13+.26*r)) * clip((r-.44*g) / (11+.39*g))
              * clip((hi-38) / (hi*.35+7));
    green[i] = w * clip((g-.75*r+4) / (.48*g+5)) * clip((r-.22*g+8) / (.47*g+3));
  }
  for (let y = 0; y < 240; y++) {
    let a = 0, b = 0, c = 0, d = 0;
    for (let x = 0, i = y*256; x < 256; x++, i++) {
      a += red[i]; b += skin[i]; c += green[i]; d += warm[i];
      R[i] = a + (y ? R[i-256] : 0);
      S[i] = b + (y ? S[i-256] : 0);
      G[i] = c + (y ? G[i-256] : 0);
      W[i] = d + (y ? W[i-256] : 0);
    }
  }
}

function sum(table, i, w, h) {
  i -= 257;
  return table[i] + table[i+256*h+w] - table[i+w] - table[i+256*h];
}

function mean(table, sites, i) {
  let value = 0;
  for (let j = 0; j < sites.length; j++) value += table[i + sites[j]];
  return value / sites.length;
}

function proposals(view) {
  const [x0, y0, x1, y1] = view || [8, 31, 234, 200];
  const list = [];
  for (let y = Math.max(7, y0); y <= Math.min(211, y1); y += 2) {
    for (let x = Math.max(x0, 7); x < Math.min(x1, 234); x += 2) {
      const i = y*256 + x;
      const shirt = sum(R, i+8*256+4, 8, 6);
      if (shirt < (view ? 1.3 : 3.1)) continue;
      const face = sum(S, i+256*3+5, 7, 5), hat = sum(R, i+256+5, 7, 3);
      const cost = .0043 * sum(R, i-514, 20, 20) + .001 * sum(W, i-514, 20, 20);
      const q = .035*shirt + .037*face + .019*hat - cost - (!view && x > 148 ? .09 : 0);
      if (q > (view ? -.05 : .16)) list.push([q, i]);
    }
  }
  list.sort((a, b) => b[0] - a[0]);
  const peaks = [];
  for (const [, i] of list) {
    if (peaks.some(j => Math.abs((i&255) - (j&255)) < 7 && Math.abs((i>>8) - (j>>8)) < 7)) continue;
    peaks.push(i);
    if (peaks.length === 10) break;
  }
  return peaks;
}

function background(i) {
  const value = 1.47 * sum(R, i, 16, 16) + .93 * sum(S, i, 16, 16)
              + .41 * sum(G, i, 16, 16) + .32 * sum(W, i, 16, 16);
  return value / 256 + .34 * sum(W, i-514, 20, 20) / 400;
}

function match(center) {
  let best = -Infinity, pos = 0, id = 0, left = 0, right = 0;
  for (let dy = -3; dy <= 3; dy++) {
    for (let dx = -3; dx <= 3; dx++) {
      const i = center + 256*dy + dx, penalty = background(i);
      for (let h = 0; h < bank.length; h++) {
        const p = bank[h];
        const score = 1.9 * mean(red, p.r, i) + 1.2 * mean(skin, p.s, i)
                    + .47 * mean(green, p.g, i) + .32 * mean(warm, p.r, i) - penalty;
        if (p.flip) left = Math.max(left, score);
        else right = Math.max(right, score);
        if (score > best) {
          best = score;
          pos = i;
          id = h;
        }
      }
    }
  }
  if (best > .13) return [pos%256, pos>>8, id, Math.round(best*1000), Math.round((right-left)*1000)];
}

function detect(view) {
  return proposals(view).map(match).filter(Boolean).sort((a, b) => b[3]-a[3]).slice(0, 5);
}

function otherRegions(row) {
  const views = [];
  // A dense local search can recover a small sprite in front of warm tiles.
  if (!row.pose.length || row.pose[0][3] < 980 || Math.abs(row.pose[0][0] - 112) > 6) {
    views.push([103, 36, 122, 199]);
  }
  if (!row.pose.length || row.pose[0][1] < 64 || row.pose[0][3] < 940) {
    views.push([9, 7, 225, 49]);
  }
  const world = row.hud.w.map(r => r.indexOf(Math.max(...r)));
  if (world[0] === 4 && world[1] === 2 && row.light[1] > 400) {
    views.push([12, 150, 126, 210], [153, 13, 226, 154], [10, 50, 180, 151]);
  }
  if (world[0] === 8 && world[1] === 4 && row.light[1] > 400) row.swim = swimming(data);
  const extra = [];
  for (const view of views) {
    for (const p of detect(view)) {
      if (p[3] < 390 || row.pose.concat(extra).some(q =>
        Math.abs(p[0]-q[0]) <= 1 && Math.abs(p[1]-q[1]) <= 1 && p[3] <= q[3])) continue;
      extra.push(p);
    }
  }
  return extra;
}

function motion(top, bottom) {
  const cost = [];
  for (let offset = -2; offset <= 16; offset++) {
    let value = 0;
    for (let y = top; y < bottom; y += 3) {
      let j = (256*y+18)*3, k = j + offset*3;
      for (let x = 18; x < 227; x += 2, k += 6, j += 6) {
        const a = previous[k]-data[j], b = previous[k+1]-data[j+1], c = previous[k+2]-data[j+2];
        value += Math.min(108, Math.abs(a) + Math.abs(b) + Math.abs(c));
      }
    }
    cost.push(Math.round(value / 50));
  }
  return cost;
}

function readFrame() {
  for (let pos = 0; pos < data.length;) {
    const count = fs.readSync(0, data, pos, data.length - pos);
    if (!count && pos === 0 && frames === null) return false;
    if (!count) throw new Error('partial RGB frame');
    pos += count;
  }
  return true;
}

const out = fs.openSync(process.argv[3], 'wx');
const samples = process.argv[4] && fs.openSync(process.argv[4], 'wx');
for (let i = origin; frames === null || i < origin + frames; i++) {
  if (!readFrame()) break;
  colors();
  const boxes = Object.create(null);
  for (const [name, first, last, ...bounds] of windows) {
    if (i >= first && i <= last) boxes[name] = detect(bounds);
  }
  const row = {i, pose: detect(), boxes, hud: hud.read(data),
               bottom: i > origin ? motion(206, 225) : [], main: i > origin ? motion(48, 206) : []};
  if (launchers) {
    Object.assign(row, survey(data));
    row.repeat = i > origin && data.equals(previous);
    row.extra = otherRegions(row);
    row.projectiles = row.light[1] > 100 ? launchers(data) : [];
  }
  if (samples !== undefined) fs.writeFileSync(samples, sample(data));
  fs.writeFileSync(out, JSON.stringify(row) + '\n');
  previous.set(data);
}
fs.closeSync(out);
if (samples !== undefined) fs.closeSync(samples);
