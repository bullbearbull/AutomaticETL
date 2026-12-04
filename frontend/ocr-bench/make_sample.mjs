#!/usr/bin/env node
/**
 * Makes the test page's sample "scanned" PDF and its right text from the
 * demo's practice report (demo-public/samples/support-report.pdf, page 1):
 * the page is rendered at 200 dpi in grey, tilted a little, blurred, given
 * noise and a grey paper tone, saved as JPEG and wrapped in an image-only PDF.
 * The right text is the same page's text layer, one line per printed line.
 *
 *   node frontend/ocr-bench/make_sample.mjs
 *
 * Needs poppler-utils (pdftoppm, pdftotext) and ImageMagick (magick or
 * convert). The outputs are committed, so the page itself needs neither.
 */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { jpegInfo } from './ocr/pdf-images.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const SOURCE = join(HERE, '..', 'demo-public', 'samples', 'support-report.pdf');
const OUT_PDF = join(HERE, 'sample', 'scan-p1.pdf');
const OUT_TEXT = join(HERE, 'sample', 'scan-p1.txt');
const DPI = 200;

/** ImageMagick 7 has one `magick` command; 6 has `convert` and `identify`. */
function imageMagick() {
  try {
    execFileSync('magick', ['-version'], { stdio: 'ignore' });
    return { convert: ['magick'], identify: ['magick', 'identify'] };
  } catch {
    execFileSync('convert', ['-version'], { stdio: 'ignore' });
    return { convert: ['convert'], identify: ['identify'] };
  }
}

const run = ([command, ...first], args, options) => execFileSync(command, [...first, ...args], options);

/** A one-page PDF, pageWidth x pageHeight points, showing `jpeg` over the whole page. */
export function imagePdf(jpeg, pageWidth, pageHeight) {
  const info = jpegInfo(jpeg);
  if (!info) throw new Error('not a JPEG');
  const colourSpace = { 1: '/DeviceGray', 3: '/DeviceRGB', 4: '/DeviceCMYK' }[info.components];
  if (!colourSpace) throw new Error(`JPEG with ${info.components} channels`);
  const content = `q ${pageWidth} 0 0 ${pageHeight} 0 0 cm /Im0 Do Q\n`;
  const parts = [Buffer.from('%PDF-1.4\n%\xe2\xe3\xcf\xd3\n', 'latin1')];
  const offsets = [];
  let length = parts[0].length;
  const add = (...chunks) => {
    for (const chunk of chunks) {
      const bytes = typeof chunk === 'string' ? Buffer.from(chunk, 'latin1') : chunk;
      parts.push(bytes);
      length += bytes.length;
    }
  };
  const object = (body) => {
    offsets.push(length);
    add(`${offsets.length} 0 obj\n`, ...body, '\nendobj\n');
  };
  object(['<< /Type /Catalog /Pages 2 0 R >>']);
  object(['<< /Type /Pages /Kids [3 0 R] /Count 1 >>']);
  object([
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${pageWidth} ${pageHeight}] `,
    '/Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>',
  ]);
  object([
    `<< /Type /XObject /Subtype /Image /Width ${info.width} /Height ${info.height} `,
    `/ColorSpace ${colourSpace} /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpeg.length} >>\nstream\n`,
    jpeg,
    '\nendstream',
  ]);
  object([`<< /Length ${content.length} >>\nstream\n${content}endstream`]);
  const xref = length;
  add(`xref\n0 ${offsets.length + 1}\n0000000000 65535 f \n`);
  for (const offset of offsets) add(`${String(offset).padStart(10, '0')} 00000 n \n`);
  add(`trailer\n<< /Size ${offsets.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`);
  return Buffer.concat(parts);
}

/** The page's text layer: printed lines, spaces squeezed, blank lines left out. */
function rightText() {
  const text = execFileSync('pdftotext', ['-layout', '-f', '1', '-l', '1', SOURCE, '-'], { encoding: 'utf8' });
  return text
    .split('\n')
    .map((line) => line.replaceAll(/\s+/g, ' ').trim())
    .filter(Boolean)
    .join('\n');
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const work = mkdtempSync(join(tmpdir(), 'ocr-sample-'));
  try {
    execFileSync('pdftoppm', ['-r', String(DPI), '-f', '1', '-l', '1', '-gray', '-singlefile', SOURCE, join(work, 'page')]);
    const page = join(work, 'page.pgm');
    const magick = imageMagick();
    const size = run(magick.identify, ['-format', '%wx%h', page], { encoding: 'utf8' });
    const scan = join(work, 'scan.jpg');
    run(magick.convert, [
      page,
      '-seed', '7',
      '-background', 'white',
      '-rotate', '0.4',
      '+repage',
      '-gravity', 'center',
      '-extent', size,
      '-blur', '0x0.6',
      '-attenuate', '0.5',
      '+noise', 'Gaussian',
      '+level', '6%,94%',
      '-quality', '72',
      scan,
    ]);
    const pdfInfo = execFileSync('pdfinfo', ['-f', '1', '-l', '1', SOURCE], { encoding: 'utf8' });
    const [, w, h] = /Page\s+1 size:\s+([\d.]+) x ([\d.]+)/.exec(pdfInfo) ?? [];
    if (!w) throw new Error('could not read the page size');
    writeFileSync(OUT_PDF, imagePdf(readFileSync(scan), Number(w), Number(h)));
    writeFileSync(OUT_TEXT, `${rightText()}\n`);
    console.log(`${OUT_PDF}\n${OUT_TEXT}`);
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
}
