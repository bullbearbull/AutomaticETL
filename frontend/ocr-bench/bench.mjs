/**
 * The test page: runs the OCR pipeline on the sample scan (or a picked file),
 * shows the timings, the boxes and the character error rate, and offers the
 * whole report as JSON. `window.ocrBench.measure()` runs the same thing for
 * the headless runner (run_headless.mjs).
 */
import { BACKENDS, OcrEngine, loadPage, webgpuStatus } from './ocr/pipeline.mjs';
import { characterErrors } from './ocr/score.mjs';

const SAMPLE = {
  pdf: new URL('./sample/scan-p1.pdf', import.meta.url).href,
  jpeg: new URL('./sample/scan-p1.jpg', import.meta.url).href,
  text: new URL('./sample/scan-p1.txt', import.meta.url).href,
  name: '예시 스캔 PDF (연습 보고서 1쪽, 200dpi)',
};

/** What "전체 측정" measures: each backend at the model's size and at 1600px. */
const MATRIX = [
  ['webgpu', 960],
  ['webgpu', 1600],
  ['cpu', 960],
  ['cpu', 1600],
];

const $ = (id) => document.getElementById(id);
const engine = new OcrEngine();
let gpu = { available: false, reason: '확인 전' };
let reports = [];

const median = (values) => {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
};
const seconds = (ms) => (ms === null || ms === undefined ? '–' : `${(ms / 1000).toFixed(2)}초`);
const percent = (rate) => (rate === null || rate === undefined ? '–' : `${(rate * 100).toFixed(1)}%`);
const ms = (value) => (value === null || value === undefined ? '–' : Math.round(value).toLocaleString('ko-KR'));

function setStatus(text, tone = '') {
  $('status').textContent = text;
  $('status').dataset.tone = tone;
}

/** Where the text the result is compared with comes from. */
const REFERENCE_LABEL = {
  sample: '정답 (예시 파일)',
  textLayer: 'PDF 안의 글자 층 (스캔본이면 이것도 기계가 읽은 글자일 수 있어요)',
  none: '비교할 글자 없음',
};

/**
 * The page to read and the text to compare with: the sample's right text, or
 * for a picked PDF its own text layer when it has one.
 */
async function pageAndReference(file, pageNumber) {
  if (file) {
    const page = await loadPage(file, pageNumber);
    const hasText = page.textLayer.replaceAll(/\s+/g, '') !== '';
    return { page, reference: hasText ? page.textLayer : null, referenceSource: hasText ? 'textLayer' : 'none', name: file.name };
  }
  // A copy of this page that cannot carry the PDF ships the PDF's JPEG instead.
  let scan = await fetch(SAMPLE.pdf).catch(() => null);
  if (!scan?.ok) scan = await fetch(SAMPLE.jpeg);
  const text = await fetch(SAMPLE.text);
  if (!scan.ok || !text.ok) throw new Error('예시 파일을 불러오지 못했어요');
  return { page: await loadPage(await scan.blob()), reference: await text.text(), referenceSource: 'sample', name: SAMPLE.name };
}

/** Reads one page `repeat` times with one setting and reports the result. */
async function measure({ backend = 'webgpu', detLongSide = 960, batchSize, repeat = 3, file = null, pageNumber = 1, onStep = () => {} } = {}) {
  if (!BACKENDS[backend]) throw new Error(`unknown backend ${backend}`);
  // One line at a time is fastest on the CPU (no padding); the GPU gains from batches.
  batchSize ??= backend === 'cpu' ? 1 : 8;
  if (backend === 'webgpu' && !gpu.available) throw new Error(`WebGPU를 쓸 수 없어요: ${gpu.reason}`);
  onStep('쪽 그림 준비 중');
  const { page, reference, referenceSource, name } = await pageAndReference(file, pageNumber);
  try {
    onStep('모델과 실행기 준비 중 (처음엔 내려받기 포함)');
    const before = engine.downloaded;
    const prepared = await engine.prepare(backend);
    const runs = [];
    let last = null;
    for (let i = 0; i < repeat; i++) {
      last = await engine.read(backend, page, { detLongSide, batchSize, onStep: (step) => onStep(`${i + 1}/${repeat}회: ${step}`) });
      runs.push({ ...last.times, boxes: last.boxes, batches: last.batches });
    }
    const errors = reference === null ? null : characterErrors(reference, last.text);
    return {
      file: name,
      page: { width: page.width, height: page.height, number: page.pageNumber, count: page.pageCount, renderMs: page.renderMs },
      backend,
      provider: BACKENDS[backend].provider,
      detLongSide,
      batchSize,
      detInput: last.detInput,
      threads: globalThis.crossOriginIsolated ? Math.min(4, navigator.hardwareConcurrency || 1) : 1,
      load: prepared.cached ? null : prepared.times,
      downloadedBytes: engine.downloaded - before,
      runs,
      firstMs: runs[0].totalMs,
      warmMs: runs.length > 1 ? Math.round(median(runs.slice(1).map((run) => run.totalMs)) * 10) / 10 : null,
      cer: errors?.cer ?? null,
      cerWithSpaces: errors?.cerWithSpaces ?? null,
      errors,
      text: last.text,
      reference,
      referenceSource,
      items: last.items,
      preview: page,
    };
  } catch (error) {
    page.bitmap.close();
    // Marks a failure of the runtime or models, as opposed to the file, for measureAuto.
    throw Object.assign(error instanceof Error ? error : new Error(String(error)), { duringRun: true });
  }
}

/**
 * What "측정" runs: WebGPU when this browser has it, and the CPU when it has
 * not or when the WebGPU run fails. The report says why the CPU was used.
 */
async function measureAuto(settings) {
  if (!gpu.available) return { ...(await measure({ ...settings, backend: 'cpu' })), fallbackReason: gpu.reason };
  try {
    return { ...(await measure({ ...settings, backend: 'webgpu' })), fallbackReason: null };
  } catch (error) {
    // A file that cannot be read fails on the CPU too, so only a failed run falls back.
    if (!error?.duringRun) throw error;
    const reason = String(error?.message ?? error);
    settings.onStep?.(`WebGPU로 못 돌아서 CPU로 다시 해요 (${reason})`);
    return { ...(await measure({ ...settings, backend: 'cpu' })), fallbackReason: reason };
  }
}

function environment() {
  return { userAgent: navigator.userAgent, webgpu: gpu, crossOriginIsolated: Boolean(globalThis.crossOriginIsolated) };
}

/** The report without the page image and boxes, as copied and as the runner gets it. */
function plain(report) {
  const { preview, items, ...rest } = report;
  return { ...rest, lines: items.length };
}

function row(cells, header = false) {
  const tr = document.createElement('tr');
  for (const cell of cells) {
    const td = document.createElement(header ? 'th' : 'td');
    td.textContent = cell;
    tr.append(td);
  }
  return tr;
}

function fillTable(table, head, rows) {
  table.replaceChildren(row(head, true), ...rows.map((cells) => row(cells)));
  table.hidden = rows.length === 0;
}

function drawPreview(report) {
  const { bitmap, width, height } = report.preview;
  const target = $('preview');
  const scale = Math.min(1, 900 / width);
  target.width = Math.round(width * scale);
  target.height = Math.round(height * scale);
  const ctx = target.getContext('2d');
  ctx.drawImage(bitmap, 0, 0, target.width, target.height);
  ctx.strokeStyle = '#ff4f00';
  ctx.lineWidth = 1.5;
  for (const item of report.items) {
    ctx.beginPath();
    item.corners.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x * scale, y * scale) : ctx.lineTo(x * scale, y * scale)));
    ctx.closePath();
    ctx.stroke();
  }
}

function figure(value, label) {
  const box = document.createElement('div');
  box.className = 'figure';
  const b = document.createElement('b');
  b.textContent = value;
  const span = document.createElement('span');
  span.textContent = label;
  box.append(b, span);
  return box;
}

function render(report) {
  $('results').hidden = false;
  $('figures').replaceChildren(
    figure(seconds(report.firstMs), '첫 회 (WebGPU는 준비 포함)'),
    figure(seconds(report.warmMs), '2회째부터 (중앙값)'),
    figure(percent(report.cer), report.referenceSource === 'textLayer' ? '글자 층과 다른 비율 (띄어쓰기 빼고)' : '글자 오류율 (띄어쓰기 빼고)'),
    figure(percent(report.cerWithSpaces), report.referenceSource === 'textLayer' ? '띄어쓰기까지 센 다른 비율' : '띄어쓰기까지 센 오류율'),
    figure(String(report.runs[0].boxes), '찾은 글자 상자'),
  );
  fillTable(
    $('runs'),
    ['회차 (ms)', '전체', '찾기 준비', '찾기 계산', '찾기 정리', '줄 자르기', '읽기 준비', '읽기 계산', '글자 풀기'],
    report.runs.map((run, i) => [
      `${i + 1}회`,
      ms(run.totalMs),
      ms(run.detPrepMs),
      ms(run.detInferMs),
      ms(run.detPostMs),
      ms(run.recCropMs),
      ms(run.recTensorMs),
      ms(run.recInferMs),
      ms(run.recDecodeMs),
    ]),
  );
  fillTable(
    $('load'),
    ['처음 준비 (ms)', '내려받기', '실행기', '찾기 모델', '읽기 모델'],
    report.load ? [['', ms(report.load.downloadMs), ms(report.load.runtimeMs), ms(report.load.detSessionMs), ms(report.load.recSessionMs)]] : [],
  );
  const confusions = report.errors?.confusions ?? [];
  $('confusions').replaceChildren(
    ...(confusions.length
      ? confusions.map(({ pair, times }) => {
          const li = document.createElement('li');
          li.textContent = `${pair} (${times}번)`;
          return li;
        })
      : [Object.assign(document.createElement('li'), { textContent: report.reference === null ? '비교할 글자가 있을 때만 셉니다' : '없음' })]),
  );
  $('ocrText').textContent = report.text;
  $('refLabel').textContent = REFERENCE_LABEL[report.referenceSource];
  $('refText').textContent = report.reference ?? '(이 파일에는 비교할 글자가 없어서 오류율을 세지 않았어요)';
  $('pageInfo').textContent = `${report.file}: ${report.page.count}쪽 중 ${report.page.number}쪽, ${report.page.width}×${report.page.height}px, 쪽 그림 준비 ${ms(report.page.renderMs)}ms. 실행: ${backendText(report)}`;
  drawPreview(report);
}

/** Which backend ran, and why the CPU when "측정" fell back to it. */
function backendText(report) {
  const label = BACKENDS[report.backend].label;
  return report.fallbackReason ? `${label} (WebGPU를 쓸 수 없어서: ${report.fallbackReason})` : label;
}

function renderMatrix() {
  fillTable(
    $('matrix'),
    ['전체 측정', '해상도', '첫 회', '2회째부터', 'CER', '상자'],
    reports.map((r) =>
      r.error
        ? [BACKENDS[r.backend].label, String(r.detLongSide || '원본'), '건너뜀', '–', '–', r.error.length > 30 ? `${r.error.slice(0, 30)}…` : r.error]
        : [BACKENDS[r.backend].label, String(r.detLongSide || '원본'), seconds(r.firstMs), seconds(r.warmMs), percent(r.cer), String(r.runs[0].boxes)],
    ),
  );
}

function options() {
  return {
    detLongSide: Number($('detLongSide').value),
    repeat: Math.min(10, Math.max(1, Number($('repeat').value) || 3)),
    file: $('file').files?.[0] ?? null,
    pageNumber: Math.max(1, Number($('pageNumber').value) || 1),
  };
}

async function busy(task) {
  for (const id of ['run', 'runAll', 'copy']) $(id).disabled = true;
  try {
    await task();
  } catch (error) {
    setStatus(String(error?.message ?? error), 'error');
  } finally {
    $('run').disabled = false;
    $('runAll').disabled = false;
    $('copy').disabled = reports.length === 0;
  }
}

function keep(report) {
  reports.at(-1)?.preview?.bitmap.close();
  render(report);
  reports.push(report);
}

$('controls').addEventListener('submit', (event) => {
  event.preventDefault();
  void busy(async () => {
    reports = [];
    $('matrix').hidden = true;
    const report = await measureAuto({ ...options(), onStep: setStatus });
    keep(report);
    const ran = report.fallbackReason ? `${BACKENDS[report.backend].label} (WebGPU 대신)` : BACKENDS[report.backend].label;
    setStatus(`끝: ${ran}, 첫 회 ${seconds(report.firstMs)}, 2회째부터 ${seconds(report.warmMs)}`);
  });
});

$('runAll').addEventListener('click', () => {
  void busy(async () => {
    reports = [];
    const { repeat, file, pageNumber } = options();
    for (const [backend, detLongSide] of MATRIX) {
      const label = `${BACKENDS[backend].label} ${detLongSide}px`;
      try {
        keep(await measure({ backend, detLongSide, repeat, file, pageNumber, onStep: (step) => setStatus(`${label} — ${step}`) }));
      } catch (error) {
        reports.push({ backend, detLongSide, error: String(error?.message ?? error) });
      }
      renderMatrix();
    }
    setStatus('전체 측정 끝. "결과 복사"로 결과를 옮길 수 있어요.');
  });
});

$('copy').addEventListener('click', () => {
  const json = JSON.stringify({ environment: environment(), reports: reports.map((r) => (r.error ? r : plain(r))) }, null, 2);
  navigator.clipboard.writeText(json).then(
    () => setStatus('결과를 복사했어요. 대화창에 붙여 주세요.'),
    () => setStatus('복사가 막혔어요. 표를 화면 캡처로 보내 주셔도 돼요.', 'error'),
  );
});

globalThis.ocrBench = {
  environment,
  /**
   * As "측정" when `backend` is 'auto' or left out, else that backend only;
   * `file` may be { name, base64 } for a file sent from outside the page.
   */
  async measure(settings) {
    const file = settings.file?.base64
      ? new File([Uint8Array.from(atob(settings.file.base64), (c) => c.charCodeAt(0))], settings.file.name)
      : null;
    const auto = settings.backend === undefined || settings.backend === 'auto';
    const report = auto ? await measureAuto({ ...settings, file }) : await measure({ ...settings, file });
    report.preview.bitmap.close();
    return plain(report);
  },
};

gpu = await webgpuStatus();
$('env').textContent = gpu.available
  ? `WebGPU 쓸 수 있음 (${[gpu.vendor, gpu.architecture, gpu.description].filter(Boolean).join(' / ') || '장치 정보 없음'}). 스레드 ${globalThis.crossOriginIsolated ? '여러 개' : '1개'}.`
  : `WebGPU 없음: ${gpu.reason}. "측정"은 CPU로 돌아요.`;
document.documentElement.dataset.ready = 'true';
