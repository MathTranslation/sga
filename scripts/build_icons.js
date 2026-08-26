#!/usr/bin/env node
// Rasterise the site icon: favicon.ico (16/32/48) + apple-touch-icon.png (180).
//
// assets/icon.svg is the source of truth for the mark — edit that,
// then re-run this script:
//
//     node scripts/build_icons.js
//
// Two deliberate departures from just scaling icon.svg:
//
//   * the 16×16 frame is drawn on the pixel grid (HINT_16 below). icon.svg's
//     3.2/64 rules land on 0.8 of a pixel at 16px and antialias to grey mush.
//     At 16px one pixel is four viewBox units, so a 4-unit stroke is crisp only
//     where its edges fall on multiples of 4 — i.e. centred at c ≡ 2 (mod 4),
//     which puts the vertices at 14 and 50 rather than 16 and 48, the dots at
//     r=6 (bbox 8…20) and the marker arms at 8 units. Same mark, same
//     silhouette, snapped: ordinary icon hinting.
//   * apple-touch-icon.png is square, not rounded: iOS masks the corners itself,
//     so shipping our own rounding would either be clipped or double-rounded.
//
// Rendering goes through the puppeteer already vendored in scripts/ for
// check_overflow.js, at deviceScaleFactor 1 so each frame is a true rasterisation
// at its own size rather than a downsample of a larger one.
const fs = require('fs');
const path = require('path');
const puppeteer = require('puppeteer');

const ROOT = path.join(__dirname, '..');
const ASSETS = path.join(ROOT, 'assets');
const SVG = fs.readFileSync(path.join(ASSETS, 'icon.svg'), 'utf8');

// The 16px frame: icon.svg's mark with every edge snapped to the 4-unit grid.
const HINT_16 = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" rx="12" fill="#7a1f1f"/>
<g stroke="#fbfaf7" stroke-width="4" stroke-linecap="butt" fill="none">
  <path d="M20 14H44"/><path d="M20 50H44"/><path d="M14 20V44"/><path d="M50 20V44"/>
  <path d="M26 34V26H34"/>
</g>
<g fill="#fbfaf7">
  <circle cx="14" cy="14" r="6"/><circle cx="50" cy="14" r="6"/>
  <circle cx="14" cy="50" r="6"/><circle cx="50" cy="50" r="6"/>
</g></svg>`;

// ICO: 6-byte header, one 16-byte directory entry per frame, then the PNG bytes.
// PNG-in-ICO is understood by every browser that is still shipping.
function ico(frames) {
  const head = Buffer.alloc(6);
  head.writeUInt16LE(0, 0);            // reserved
  head.writeUInt16LE(1, 2);            // type: icon
  head.writeUInt16LE(frames.length, 4);
  let offset = 6 + 16 * frames.length;
  const dir = [], data = [];
  for (const { size, png } of frames) {
    const e = Buffer.alloc(16);
    e.writeUInt8(size === 256 ? 0 : size, 0);   // width  (0 means 256)
    e.writeUInt8(size === 256 ? 0 : size, 1);   // height
    e.writeUInt8(0, 2);                         // palette size: none
    e.writeUInt8(0, 3);                         // reserved
    e.writeUInt16LE(1, 4);                      // colour planes
    e.writeUInt16LE(32, 6);                     // bits per pixel
    e.writeUInt32LE(png.length, 8);
    e.writeUInt32LE(offset, 12);
    offset += png.length;
    dir.push(e);
    data.push(png);
  }
  return Buffer.concat([head, ...dir, ...data]);
}

(async () => {
  const browser = await puppeteer.launch();
  const page = await browser.newPage();

  // Renders one SVG at exactly size × size CSS px on a transparent page.
  async function shot(svg, size) {
    await page.setViewport({ width: size, height: size, deviceScaleFactor: 1 });
    await page.setContent(
      `<!doctype html><meta charset="utf-8">
       <style>html,body{margin:0;padding:0;background:transparent}
       img{display:block;width:${size}px;height:${size}px}</style>
       <img src="data:image/svg+xml;utf8,${encodeURIComponent(svg)}">`,
      { waitUntil: 'load' });
    // An <img> renders SVG as strict XML and shows a broken-image placeholder on
    // malformed input — including the easy mistake of a double hyphen inside an
    // XML comment. Screenshotting that placeholder would silently ship a dead
    // icon, so refuse to build unless the SVG actually decoded.
    const ok = await page.$eval('img', (el) => el.naturalWidth > 0 && el.naturalHeight > 0);
    if (!ok) throw new Error(`SVG failed to parse — no icon rendered at ${size}px`);
    const img = await page.$('img');
    return Buffer.from(await img.screenshot({ omitBackground: true }));
  }

  const frames = [
    { size: 16, png: await shot(HINT_16, 16) },
    { size: 32, png: await shot(SVG, 32) },
    { size: 48, png: await shot(SVG, 48) },
  ];
  fs.writeFileSync(path.join(ASSETS, 'favicon.ico'), ico(frames));

  // Square (rx=0) and opaque: iOS rounds and composites it itself.
  const touch = SVG.replace(/rx="12"/, 'rx="0"');
  fs.writeFileSync(path.join(ASSETS, 'apple-touch-icon.png'), await shot(touch, 180));

  await browser.close();
  console.log('favicon.ico (16/32/48) + apple-touch-icon.png (180) written from icon.svg');
})();
