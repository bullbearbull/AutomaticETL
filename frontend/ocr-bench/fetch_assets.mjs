#!/usr/bin/env node
/**
 * Downloads what the OCR test page needs into ./assets/ (not committed):
 * the ONNX Runtime Web files, pdf.js (to draw PDF pages) and the PP-OCRv5
 * detection and Korean recognition models. Every download is checked against
 * the hash pinned below, so a changed file on any site stops the script
 * instead of reaching the page.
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

/**
 * npm packages: the registry's own integrity value for each tarball, and the
 * SHA-256 of every file taken from it (saved under assets/<dir>/).
 *
 * onnxruntime-web: ort.min.mjs runs WebGPU (and CPU) through the JSEP files,
 * which need no eval; ort.wasm.min.mjs is the smaller CPU-only build. The
 * newer ort.webgpu bundle is left out: its runtime calls `new Function`, which
 * the demo's Content-Security-Policy blocks.
 *
 * pdfjs-dist draws PDF pages. Its wasm decoders cover JBIG2, JPEG 2000 and
 * colour profiles; the CMaps are the Korean ones, for PDFs whose Korean fonts
 * are not embedded.
 */
const PACKAGES = [
  {
    name: 'onnxruntime-web',
    version: '1.31.1',
    dir: 'ort',
    integrity: 'sha512-5GeH+bWQ+HxM10z7erGlsWqryrwMbSvm/1tkIsKTT48g0fI19VXVVC435t4t7VsPdSQeS7NmuZPXrQ73k82URw==',
    files: {
      'dist/ort.min.mjs': '52a134dde25935f0b3d31aae963f5b858583cd356c5ba05a0c50cc62eb786d72',
      'dist/ort-wasm-simd-threaded.jsep.mjs': '7838b4b2e77d6f1a739cd0de800e7f18a089328b365e6af4d416a88a94fd7fd3',
      'dist/ort-wasm-simd-threaded.jsep.wasm': '5ab8361783822d02a57d1e97cf2514bceb451a628f2b29ae0d7b6e618201ff8f',
      'dist/ort.wasm.min.mjs': 'c21d9c326d453a4a61398270c804d5979e118540597cb0c07f7b3d64e6098234',
      'dist/ort-wasm-simd-threaded.mjs': '30ed0b5cd1182ede931fea448afb567d4dc705ec957af09f108a2be5f770dac3',
      'dist/ort-wasm-simd-threaded.wasm': '4b884c203b0fa48d057be3332c65513ff85aa3c5bddd6946acc0fab7ecda001d',
    },
  },
  {
    name: 'pdfjs-dist',
    version: '6.5.438',
    dir: 'pdfjs',
    integrity: 'sha512-vg8Pw1x+AFKy4AMDvhuWl5cOYV8d698UoEANoFFhc79hqXDnZQqnOXoxw3HG907WHOg1JYOvLhP756boddFxpA==',
    files: {
      'build/pdf.min.mjs': '3a88402882cfa3e7e72c2c9b5149f52f0f88baf1c5b62aa11a41abdbc2072440',
      'build/pdf.worker.min.mjs': '1e64c8240e54735ec5913b37acd5134747799cb8c6bb3777c70adbc01232d2aa',
      'wasm/jbig2.wasm': '466f45c2a61a698152fb5400c27e56ff2ceb73dcb71fde3fc366a502308eaab0',
      'wasm/openjpeg.wasm': '7ea4b2b04613370ad4e9c1162da750cc88b4b176eac0d0c164b3caff23fc0a46',
      'wasm/qcms_bg.wasm': '663d86126d5f5fcb1c61490f94353e2a8375660b8c5498ab3ebab5a34b08800e',
      LICENSE: '0d542e0c8804e39aa7f37eb00da5a762149dc682d7829451287e11b938e94594',
      'cmaps/Adobe-Korea1-0.bcmap': 'dfb8c3874f0e5a8c3acf597d2c12d2b63e90bc5e4f0fce990ec4c56077d80b32',
      'cmaps/Adobe-Korea1-1.bcmap': '62f277b7b1c441c007797ae707d5c37258d029ce4661a2b911e2e1ee35e6adc1',
      'cmaps/Adobe-Korea1-2.bcmap': '1d77068af462f96d7ad28ad7e7d43eef6423c685b479d7dc25ff5df38db0380d',
      'cmaps/Adobe-Korea1-UCS2.bcmap': '857b723088be97255053562bfa41bd1075a7f7910d3bab59a0645c8bbc7060ff',
      'cmaps/KSC-EUC-H.bcmap': '6784e16dbc5861c036c23d3e55f0d4ba0975a3e464da0ee8e49bcfff0be070c4',
      'cmaps/KSC-EUC-V.bcmap': 'fdb36bad85e9924823d49db374067988e024cf80fc894711f2c9178951cbbe95',
      'cmaps/KSC-H.bcmap': 'c1f6d61f1d3304fd539a65ae72624fa567ecc3853bf52e283958a7a2515b3eee',
      'cmaps/KSC-Johab-H.bcmap': '939993d213f68db763bf156217c217ae23af082b91a0eacecf3d11eb4ff8ef8c',
      'cmaps/KSC-Johab-V.bcmap': '5d61967aac0e666def721e8b8d0fed8f95a879a14f2e76ce516c3d11c621e519',
      'cmaps/KSC-V.bcmap': 'd7da5afd9f1fe74816d79c9325f0139a4efb6438664ebfdf9a7aa92f3034360f',
      'cmaps/KSCms-UHC-H.bcmap': '5b70d8f6a4fa9e2283dc649f0ff95d906d56efbee50a20e8d2faec3a8fed078e',
      'cmaps/KSCms-UHC-HW-H.bcmap': 'a5e6ba22aceb02fdedee11bfb9ed138463d89e85b87810b9f075b469d936f8ec',
      'cmaps/KSCms-UHC-HW-V.bcmap': '890332a6a26880d463a12f2a6ff048bf9cf7e45077cfb1ca8815b89baa7bf411',
      'cmaps/KSCms-UHC-V.bcmap': '1631b531c9a40c8cbe24c2317dba107362e49fa6e18af620414d627c111d570c',
      'cmaps/KSCpc-EUC-H.bcmap': '709480682c55cedbb0124b9960d78e28febeee0df2e34607d61aac6601647ec7',
      'cmaps/KSCpc-EUC-V.bcmap': '031707887d6fc2378a36cdb6775334fd7a236c3f95048d8436abf43fe26fc49d',
      'cmaps/UniKS-UCS2-H.bcmap': 'a1081396ab4adb6f4a5b6c15f896963c244c1c9bcb65ce5616d06096a1b9811c',
      'cmaps/UniKS-UCS2-V.bcmap': '6cab547431958fbdc1d401d06ebd4dd61a73f5509a10f974df32bcbca11a2e43',
      'cmaps/UniKS-UTF16-H.bcmap': '42d35b396286499dfae1737a07adb3a64500df37b426580bfb1d3ea872938519',
      'cmaps/UniKS-UTF16-V.bcmap': '5bdb7390c80dcc136cb47d41dc7460082560969c17322ee739fe3020fb642410',
      'cmaps/UniKS-UTF32-H.bcmap': '3a01ec51ed1b828101351e337ffb8250abe11880032e5210f881170fed2588de',
      'cmaps/UniKS-UTF32-V.bcmap': 'dfda895eceaed081af030dbbb962b49629eea817fc3c02bae15db93d0c68acd7',
      'cmaps/UniKS-UTF8-H.bcmap': '3fac9c65145f72d7d42157a3b9c5ed6904632184e6a0888f2b828699afd2002f',
      'cmaps/UniKS-UTF8-V.bcmap': '9ecc6cf30dd354b9778ddba163b6cc7302b087ce9f39d1ba73472d2b75ed13ca',
    },
  },
];

/** Where a package file is saved: dist/ and build/ files go to the package folder's top. */
const savedPath = (pkg, file) => join(ASSETS, pkg.dir, file.replace(/^(dist|build)\//, ''));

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

async function fetchPackage(pkg) {
  const missing = [];
  for (const [file, hash] of Object.entries(pkg.files)) {
    if (!(await alreadyThere(savedPath(pkg, file), hash))) missing.push(file);
  }
  if (missing.length === 0) return;
  console.log(`${pkg.name} ${pkg.version} 받는 중`);
  const tarball = await download(`https://registry.npmjs.org/${pkg.name}/-/${pkg.name}-${pkg.version}.tgz`);
  const integrity = `sha512-${createHash('sha512').update(tarball).digest('base64')}`;
  if (integrity !== pkg.integrity) throw new Error(`${pkg.name} tarball: ${integrity}, expected ${pkg.integrity}`);
  const files = readTar(gunzipSync(tarball));
  for (const file of missing) {
    const bytes = files.get(`package/${file}`);
    if (!bytes) throw new Error(`${pkg.name} tarball has no ${file}`);
    const path = savedPath(pkg, file);
    await mkdir(dirname(path), { recursive: true });
    await saveChecked(path, bytes, pkg.files[file]);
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
  for (const pkg of PACKAGES) await fetchPackage(pkg);
  await fetchModels();
  console.log(`준비 끝: ${ASSETS}`);
}
