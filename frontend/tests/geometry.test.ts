// Run with: node --test tests/  (Node >= 23 strips TypeScript types natively)
import { test } from "node:test";
import assert from "node:assert/strict";
import { containerToNorm, fitLetterbox, normalUnit, normToContainer, pxToContainer } from "../lib/geometry.ts";

const close = (a: number, b: number, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);

test("landscape frame in a square box is letterboxed top/bottom", () => {
  const lb = fitLetterbox(1280, 720, 800, 800);
  close(lb.scale, 0.625);
  close(lb.offsetX, 0);
  close(lb.offsetY, (800 - 450) / 2);
});

test("portrait frame in a landscape box is pillarboxed left/right", () => {
  const lb = fitLetterbox(720, 1280, 800, 600);
  close(lb.offsetY, 0);
  close(lb.offsetX, (800 - 720 * (600 / 1280)) / 2);
});

test("round trip normalised <-> container", () => {
  const lb = fitLetterbox(1920, 1080, 1013, 777);
  for (const p of [[0, 0], [1, 1], [0.3, 0.8], [0.5, 0.5]] as [number, number][]) {
    const c = normToContainer(lb, p);
    const back = containerToNorm(lb, c, false)!;
    close(back[0], p[0]);
    close(back[1], p[1]);
  }
});

test("clicks in the bars are rejected or clamped", () => {
  const lb = fitLetterbox(1280, 720, 1000, 1000);
  assert.equal(containerToNorm(lb, [500, 10], false), null);
  const c = containerToNorm(lb, [500, 10], true)!;
  close(c[0], 0.5);
  close(c[1], 0);
});

test("editor click maps to the same working pixel as the backend", () => {
  // Same case as backend/tests/test_geometry.py::test_letterbox_maps_to_working_pixels
  const lb = fitLetterbox(1280, 720, 640, 480);
  const [u, v] = containerToNorm(lb, [320, 330])!;
  close(u * 1280, 640);
  close(v * 720, 540);
  const [cx, cy] = pxToContainer(lb, [640, 540], 1280, 720);
  close(cx, 320);
  close(cy, 330);
});

test("normal of a left-to-right line points down (y-down image space)", () => {
  const [nx, ny] = normalUnit([0, 100], [200, 100]);
  close(nx, 0);
  close(ny, 1);
});
