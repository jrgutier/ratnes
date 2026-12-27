// Normalized correlations against a font extracted from this ROM.
// Register each block of digits on the letters in the row above it.
'use strict';

function font(tile) {
  const f = new Float64Array(64);
  for (let i = 0; i < f.length; i++) {
    for (let y = -1; y <= 1; y++) {
      for (let x = -1; x <= 1; x++) {
        if ((i & 7) + x < 0 || (i & 7) + x >= 8) continue;
        const v = tile[i + x + 8 * y] || 0;
        f[i] += v * (x === 0 ? .61 : .195) * (y === 0 ? .7 : .15);
      }
    }
  }
  let sum = 0, sq = 0;
  for (const v of f) {
    sum += v;
    sq += v * v;
  }
  const len = Math.sqrt(sq - sum * sum / 64);
  return f.map(v => (v - sum / 64) / len);
}

class Hud {
  constructor(glyphs) {
    this.fonts = glyphs.map(font);
    this.grey = new Float64Array(256 * 40);
    this.patch = new Float64Array(64);
  }

  sample(x, y) {
    let i = Math.floor(y) * 256 + Math.floor(x), k = 0, sum = 0, sq = 0;
    const dx = x % 1, dy = y % 1;
    const a = (1 - dx) * (1 - dy), b = dx * (1 - dy), c = (1 - dx) * dy, d = dx * dy;
    const g = this.grey;
    for (let v = 0; v < 8; v++, i += 248) {
      for (let u = 0; u < 8; u++, i++) {
        const z = g[i] * a + g[i+1] * b + g[i+256] * c + g[i+257] * d;
        this.patch[k++] = z;
        sum += z;
        sq += z * z;
      }
    }
    return 1 / Math.sqrt(Math.max(100, sq - sum * sum / 64));
  }

  dot(index) {
    const f = this.fonts[index];
    let z = 0;
    for (let i = 0; i < 64; i++) z += this.patch[i] * f[i];
    return z;
  }

  align(x, indices, dx, dy, range, step) {
    let high = -Infinity, best;
    for (let j = -range; j <= range; j++) {
      for (let i = -range; i <= range; i++) {
        const u = dx + step * i, v = dy + step * j;
        let value = 0;
        for (let k = 0; k < indices.length; k++) {
          const scale = this.sample(x + k * 8 + u, 16 + v);
          value += this.dot(indices[k]) * scale;
        }
        value = value / indices.length - .015 * (i*i + j*j) * step;
        if (value > high) {
          high = value;
          best = [u, v, Math.round(1000 * value)];
        }
      }
    }
    return best;
  }

  register(name, x) {
    const glyphs = Array.from(name, c => parseInt(c, 36));
    const [dx, dy] = this.align(x, glyphs, 0, 1, 3, 1);
    const [u, v, score] = this.align(x, glyphs, dx, dy, 2, .33);
    const cells = glyphs.map((k, i) => this.align(x + 8 * i, [k], u, v, 3, .25));
    return {u, v, score, cells};
  }

  digit(x, dx, dy) {
    const ranks = new Float64Array(10);
    for (let j = -2; j <= 2; j++) {
      for (let i = -2; i <= 2; i++) {
        const gain = this.sample(x + dx + .35 * i, 24 + dy + .35 * j);
        const penalty = (i*i + j*j) * .011;
        for (let k = 0; k <= 9; k++) {
          ranks[k] = Math.max(ranks[k], this.dot(k) * gain - penalty);
        }
      }
    }
    return Array.from(ranks, t => Math.round(t * 1000));
  }

  row({u, v, cells}, start, count, skip = 0) {
    const result = [];
    for (let i = 0; i < count; i++) {
      const [x, y] = cells[Math.min(cells.length - 1, i + skip)];
      result.push(this.digit(start + 8*i, .74*x + .26*u, .74*y + .26*v));
    }
    return result;
  }

  read(buf) {
    for (let i = 0; i < this.grey.length; i++) {
      this.grey[i] = .65 * buf[3*i] + .3 * buf[3*i+1] + .05 * buf[3*i+2];
    }
    const left = this.register('MARIO', 24);
    const right = this.register('TIME', 200);
    const middle = this.register('WORLD', 144);
    const coins = [104, 112].map(x => this.digit(x, (left.u + middle.u)/2, (left.v + middle.v)/2));
    const world = this.row(middle, 152, 3, 1);
    const align = [left, middle, right].map(t => [Math.round(t.u*100), Math.round(t.v*100), t.score]);
    return {t: this.row(right, 208, 3, 1), s: this.row(left, 24, 6), c: coins,
            w: [world[0], world[2]], align};
  }
}

module.exports = Hud;
