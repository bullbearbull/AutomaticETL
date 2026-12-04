#!/usr/bin/env node
/**
 * Runs the test page in headless Chromium and prints each setting's result
 * as JSON lines: what a cloud machine without a graphics chip can measure.
 *
 *   node frontend/ocr-bench/run_headless.mjs [--backend=cpu] [--sizes=960,1600] [--repeat=3] [--batch=N]
 *                                            [--file=scan.pdf] [--page=1]
 *                                            [--isolated] [--swiftshader] [--out=result.json]
 *
 * --backend=auto does what the page's "측정" button does: WebGPU, and the CPU
 * when WebGPU is missing or fails. Without --file it reads the sample scan;
 * with it, page --page of that PDF (or that image), compared with the PDF's
 * own text layer when it has one.
 *
 * --swiftshader turns on Chromium's software WebGPU, which checks that the
 * WebGPU path reads the same text; its speed says nothing about a real GPU.
 */
import { readFile, writeFile } from 'node:fs/promises';
import { basename } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
import { startServer } from './serve.mjs';

const arg = (name, fallback) => {
  const found = process.argv.find((a) => a.startsWith(`--${name}=`));
  return found ? found.slice(name.length + 3) : fallback;
};
const flag = (name) => process.argv.includes(`--${name}`);

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const backends = arg('backend', 'cpu').split(',');
  const sizes = arg('sizes', '960').split(',').map(Number);
  const repeat = Number(arg('repeat', '3'));
  const batchSize = arg('batch', '') === '' ? undefined : Number(arg('batch', ''));
  const isolated = flag('isolated');
  const port = Number(arg('port', '8766'));
  const out = arg('out', '');
  const filePath = arg('file', '');
  const file = filePath ? { name: basename(filePath), base64: (await readFile(filePath)).toString('base64') } : null;
  const pageNumber = Number(arg('page', '1'));

  const server = await startServer({ port, isolated });
  const browser = await chromium.launch({
    args: flag('swiftshader') ? ['--enable-unsafe-webgpu', '--use-webgpu-adapter=swiftshader', '--enable-features=Vulkan'] : [],
  });
  const results = [];
  try {
    const page = await browser.newPage();
    const problems = [];
    page.on('console', (message) => {
      if (message.type() === 'error' || message.type() === 'warning') problems.push(`${message.type()}: ${message.text()}`);
    });
    page.on('pageerror', (error) => problems.push(`pageerror: ${error.message}`));
    await page.goto(`http://127.0.0.1:${port}/`);
    await page.waitForSelector('html[data-ready="true"]', { timeout: 30_000 });
    const environment = await page.evaluate(() => globalThis.ocrBench.environment());
    console.log(JSON.stringify({ environment }));
    for (const backend of backends) {
      for (const detLongSide of sizes) {
        const started = Date.now();
        try {
          const report = await page.evaluate((settings) => globalThis.ocrBench.measure(settings), { backend, detLongSide, batchSize, repeat, file, pageNumber });
          results.push(report);
          const { text, reference, errors, ...summary } = report;
          console.log(JSON.stringify({ ...summary, confusions: errors?.confusions?.slice(0, 8), wallMs: Date.now() - started }));
        } catch (error) {
          results.push({ backend, detLongSide, error: String(error?.message ?? error) });
          console.log(JSON.stringify(results.at(-1)));
        }
      }
    }
    if (problems.length) console.log(JSON.stringify({ consoleProblems: problems.slice(0, 20) }));
    if (out) await writeFile(out, JSON.stringify({ environment, results }, null, 2));
  } finally {
    await browser.close();
    server.close();
  }
}
