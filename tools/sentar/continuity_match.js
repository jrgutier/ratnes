'use strict';

// No time smoothing or monotone path here. Score all candidates in a broad
// interval to preserve sudden changes of phase and nonmonotone matches.
const fs = require('node:fs');
const zlib = require('node:zlib');
const edges = require('./continuity_edges.js');

async function reference(screens, palette, rows) {
  const rgb = fs.readFileSync(palette);
  if (rgb.length<192) throw new Error('incomplete palette');
  const lut = Uint8Array.from({length:64}, (_,k) =>
    Math.round(.299*rgb[k*3]+.587*rgb[k*3+1]+.114*rgb[k*3+2]));
  const rc = edges.sites(256, 240);
  const stream = fs.createReadStream(screens).pipe(zlib.createGunzip());
  const result = [];
  const frame = Buffer.alloc(256*240);
  let n = 0;
  for await (const chunk of stream) {
    for (let start = 0; start<chunk.length;) {
      const k = chunk.copy(frame,n,start);
      n+=k;
      start+=k;
      if (n===frame.length) {
        result.push(edges.fingerprint(frame,rc,256,lut,23));
        n=0;
        if (result.length>rows) throw new Error('too many replay frames');
      }
    }
  }
  if (n || result.length!==rows) throw new Error('incomplete replay file');
  return result;
}

async function main() {
  const [config,path] = process.argv.slice(2);
  const {screens,palette,centers,span,rows} = JSON.parse(fs.readFileSync(config));
  const stream = fs.readFileSync(path);
  if (stream.length!==edges.size*centers.length) throw new Error('contrast sample count mismatch');
  const frames = await reference(screens,palette,rows);
  const scores = Buffer.alloc(2*(2*span+1)*centers.length);
  let index = 0;
  for (let i=0; i<centers.length; i++) {
    const observed = new Uint32Array(stream.buffer,stream.byteOffset+edges.size*i,edges.words+1);
    for (let j=centers[i]-span; j<=centers[i]+span; j++) {
      const match = frames[j] ? edges.agreement(observed,frames[j]) : 0;
      scores.writeUInt16LE(match,index);
      index+=2;
    }
  }
  process.stdout.write(scores);
}
main().catch(e => { console.error(e.message); process.exitCode=1; });
