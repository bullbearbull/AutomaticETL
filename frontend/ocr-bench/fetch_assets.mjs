#!/usr/bin/env node
/**
 * Downloads what the OCR test page needs into ./assets/ (not committed):
 * the ONNX Runtime Web files and the PP-OCRv5 detection and Korean recognition
 * models. Every download is checked against the hash pinned below, so a
 * changed file on either site stops the script instead of reaching the page.
 *
 *   node frontend/ocr-bench/fetch_assets.mjs
 *
 * Behind a proxy that Node's fetch does not read by itself, run it with
 * NODE_USE_ENV_PROXY=1 (Node 22.21 or later).
 */
import { createHash } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gunzipSync } from 'node:zlib';
import { parseCharacterDict } from './ocr/dict.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const ASSETS = join(HERE, 'assets');

const ORT_VERSION = '1.31.1';
const ORT_TARBALL = `https://registry.npmjs.org/onnxruntime-web/-/onnxruntime-web-${ORT_VERSION}.tgz`;
/** The npm registry's own integrity value for the tarball. */
const ORT_INTEGRITY = 'sha512-5GeH+bWQ+HxM10z7erGlsWqryrwMbSvm/1tkIsKTT48g0fI19VXVVC435t4t7VsPdSQeS7NmuZPXrQ73k82URw==';
/**
 * Two builds: ort.min.mjs runs WebGPU (and CPU) through the JSEP files, which
 * need no eval; ort.wasm.min.mjs is the smaller CPU-only build. The newer
 * ort.webgpu bundle is left out: its runtime calls `new Function`, which the
 * demo's Content-Security-Policy blocks.
 */
const ORT_FILES = {
  'ort.min.mjs': '52a134dde25935f0b3d31aae963f5b858583cd356c5ba05a0c50cc62eb786d72',
  'ort-wasm-simd-threaded.jsep.mjs': '7838b4b2e77d6f1a739cd0de800e7f18a089328b365e6af4d416a88a94fd7fd3',
  'ort-wasm-simd-threaded.jsep.wasm': '5ab8361783822d02a57d1e97cf2514bceb451a628f2b29ae0d7b6e618201ff8f',
  'ort.wasm.min.mjs': 'c21d9c326d453a4a61398270c804d5979e118540597cb0c07f7b3d64e6098234',
  'ort-wasm-simd-threaded.mjs': '30ed0b5cd1182ede931fea448afb567d4dc705ec957af09f108a2be5f770dac3',
  'ort-wasm-simd-threaded.wasm': '4b884c203b0fa48d057be3332c65513ff85aa3c5bddd6946acc0fab7ecda001d',
};

/** PaddlePaddle's official ONNX exports (Apache-2.0), pinned to a commit. */
const MODELS = [
  {
    url: 'https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_det_onnx/resolve/e6f4fa85f00e168c862bc462aebca69eef9b3d3d/inference.onnx',
    save: 'det.onnx',
    sha256: 'a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d',
  },
  {
    url: 'https://huggingface.co/PaddlePaddle/korean_PP-OCRv5_mobile_rec_onnx/resolve/5c6f574b8e2230adf4287b33e736d71b9fabd28e/inference.onnx',
    save: 'rec_korean.onnx',
    sha256: '92f0b7785e64fc9090106a241cf4c1eb97472824558272751b88a2a4476d3a08',
  },
  {
    url: 'https://huggingface.co/PaddlePaddle/korean_PP-OCRv5_mobile_rec_onnx/resolve/5c6f574b8e2230adf4287b33e736d71b9fabd28e/inference.yml',
    save: 'rec_korean.yml',
    sha256: 'f757fa1c40e99edcf27e9cce879b93eb2a51fa46f5ef39095689b8c37dd75998',
  },
];

/** Characters in the Korean model's dictionary (its yml lists them). */
const REC_DICT_SIZE = 11945;

const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex');

async function download(url) {
  const response = await fetch(url, { redirect: 'follow' });
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  return Buffer.from(await response.arrayBuffer());
}

/** Reads the regular files of an uncompressed tar archive. */
export function readTar(tar) {
  const files = new Map();
  let offset = 0;
  while (offset + 512 <= tar.length) {
    const header = tar.subarray(offset, offset + 512);
    if (header.every((byte) => byte === 0)) break;
    const field = (start, length) => header.subarray(start, start + length).toString('latin1').replace(/\0.*$/s, '');
    const prefix = field(345, 155);
    const name = prefix ? `${prefix}/${field(0, 100)}` : field(0, 100);
    const size = Number.parseInt(field(124, 12).trim() || '0', 8);
    const type = field(156, 1);
    const dataStart = offset + 512;
    if (type === '0' || type === '') files.set(name, tar.subarray(dataStart, dataStart + size));
    offset = dataStart + Math.ceil(size / 512) * 512;
  }
  return files;
}

async function saveChecked(path, bytes, expected) {
  const actual = sha256(bytes);
  if (actual !== expected) throw new Error(`${path}: sha256 ${actual}, expected ${expected}`);
  await writeFile(path, bytes);
}

async function alreadyThere(path, expected) {
  try {
    return sha256(await readFile(path)) === expected;
  } catch {
    return false;
  }
}

async function fetchOrt() {
  const dir = join(ASSETS, 'ort');
  await mkdir(dir, { recursive: true });
  const missing = [];
  for (const [name, hash] of Object.entries(ORT_FILES)) {
    if (!(await alreadyThere(join(dir, name), hash))) missing.push(name);
  }
  if (missing.length === 0) return;
  console.log(`onnxruntime-web ${ORT_VERSION} 받는 중`);
  const tarball = await download(ORT_TARBALL);
  const integrity = `sha512-${createHash('sha512').update(tarball).digest('base64')}`;
  if (integrity !== ORT_INTEGRITY) throw new Error(`onnxruntime-web tarball: ${integrity}, expected ${ORT_INTEGRITY}`);
  const files = readTar(gunzipSync(tarball));
  for (const name of missing) {
    const bytes = files.get(`package/dist/${name}`);
    if (!bytes) throw new Error(`onnxruntime-web tarball has no dist/${name}`);
    await saveChecked(join(dir, name), bytes, ORT_FILES[name]);
  }
}

async function fetchModels() {
  const dir = join(ASSETS, 'models');
  await mkdir(dir, { recursive: true });
  for (const model of MODELS) {
    const path = join(dir, model.save);
    if (await alreadyThere(path, model.sha256)) continue;
    console.log(`${model.save} 받는 중`);
    await saveChecked(path, await download(model.url), model.sha256);
  }
  const dict = parseCharacterDict(await readFile(join(dir, 'rec_korean.yml'), 'utf8'));
  if (dict.length !== REC_DICT_SIZE) throw new Error(`rec dictionary: ${dict.length} characters, expected ${REC_DICT_SIZE}`);
  await writeFile(join(dir, 'rec_korean_dict.json'), JSON.stringify(dict));
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  await fetchOrt();
  await fetchModels();
  console.log(`준비 끝: ${ASSETS}`);
}
