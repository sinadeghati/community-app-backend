import assert from "node:assert/strict";
import {
  COVER_OUTPUT,
  baseScale,
  coverAspect,
  galleryTileSize,
  maximumZoom,
  outputSize,
} from "./imageFrame.ts";

const coverRatio = COVER_OUTPUT.width / COVER_OUTPUT.height;
assert.equal(coverRatio, coverAspect());
assert.notEqual(Number(coverRatio.toFixed(2)), 1.78);

const wide = { width: 2400, height: 500 };
const fit = baseScale("fit", COVER_OUTPUT.width, COVER_OUTPUT.height, wide.width, wide.height);
const fittedWidth = wide.width * fit;
const fittedHeight = wide.height * fit;
assert.ok(fittedWidth <= COVER_OUTPUT.width + 0.01);
assert.ok(fittedHeight < COVER_OUTPUT.height);
assert.ok(Math.abs(fittedWidth - COVER_OUTPUT.width) < 0.01);

const fill = baseScale("fill", COVER_OUTPUT.width, COVER_OUTPUT.height, wide.width, wide.height);
assert.ok(wide.width * fill > COVER_OUTPUT.width);
assert.ok(wide.height * fill <= COVER_OUTPUT.height + 0.01);

assert.equal(baseScale("fit", 200, 100, 100, 50), 2);
assert.equal(baseScale("fill", 200, 100, 100, 50), 2);

const tiny = baseScale("fit", 820, 820, 40, 40);
assert.equal(maximumZoom(tiny), 1);
const large = baseScale("fit", 1170, 780, 4000, 3000);
assert.ok(maximumZoom(large) > 1);

const tile = galleryTileSize();
assert.ok(tile.aspect > 1);
assert.ok(tile.aspect < 1.4);
const tileOutput = outputSize("gallery", "tile", 800, 800, 0);
assert.equal(tileOutput.width / tileOutput.height, tile.aspect);

const original = outputSize("gallery", "original", 800, 2000, 0);
assert.equal(original.width, 640);
assert.equal(original.height, 1600);
const rotated = outputSize("gallery", "original", 800, 2000, 90);
assert.equal(rotated.width, 1600);
assert.equal(rotated.height, 640);

console.log("imageFrame tests passed");
