import assert from 'node:assert/strict';
import { test } from 'node:test';
import { checkTone, normalizeDoctorReport } from '../../src/features/settings/api.ts';

test('normalizeDoctorReport keeps the server report as is', () => {
  const report = normalizeDoctorReport({
    version: '0.0.0-test',
    python_version: '3.12.9',
    platform: 'TestOS 1.0',
    supported_extensions: ['.pdf', '.hwp'],
    checks: [
      {
        name: 'PDF 파서 (예시)',
        category: 'core_parser',
        available: true,
        detail: '설치됨',
        install_hint: '',
      },
      {
        name: '예시 OCR',
        category: 'optional_vision',
        available: false,
        detail: '미설치',
        install_hint: 'pip install example-ocr',
      },
    ],
  });
  assert.equal(report.version, '0.0.0-test');
  assert.equal(report.python_version, '3.12.9');
  assert.equal(report.platform, 'TestOS 1.0');
  assert.deepEqual(report.supported_extensions, ['.pdf', '.hwp']);
  assert.equal(report.checks.length, 2);
  assert.deepEqual(report.checks[1], {
    name: '예시 OCR',
    category: 'optional_vision',
    available: false,
    detail: '미설치',
    install_hint: 'pip install example-ocr',
  });
});

test('an unknown category is treated as optional, never as a broken core', () => {
  const check = {
    name: '예시 기능',
    category: 'future_backend',
    available: false,
    detail: '',
    install_hint: '',
  };
  assert.equal(checkTone(check), 'optionalMissing');
  assert.equal(checkTone({ ...check, available: true }), 'available');
  assert.equal(checkTone({ ...check, category: 'core_parser' }), 'coreMissing');
  assert.equal(checkTone({ ...check, category: 'optional_renderer' }), 'optionalMissing');
  assert.equal(checkTone({ ...check, category: 'docindex' }), 'optionalMissing');
});

test('an empty checks list and no extensions stay empty', () => {
  const report = normalizeDoctorReport({
    version: '0.0.0-test',
    python_version: '3.12.9',
    platform: 'TestOS 1.0',
    supported_extensions: [],
    checks: [],
  });
  assert.deepEqual(report.checks, []);
  assert.deepEqual(report.supported_extensions, []);
});

test('missing fields become empty values instead of crashing', () => {
  const report = normalizeDoctorReport({
    checks: [null, { name: '예시 기능' }, { available: 'yes' }],
  });
  assert.equal(report.version, '');
  assert.equal(report.python_version, '');
  assert.equal(report.platform, '');
  assert.deepEqual(report.supported_extensions, []);
  assert.deepEqual(report.checks, [
    { name: '기능 1', category: '', available: false, detail: '', install_hint: '' },
    { name: '예시 기능', category: '', available: false, detail: '', install_hint: '' },
    { name: '기능 3', category: '', available: false, detail: '', install_hint: '' },
  ]);
  // A truthy non-boolean is not "available".
  assert.equal(report.checks[2]?.available, false);
});

test('a body that is not an object normalizes to an empty report', () => {
  for (const payload of [null, undefined, 'text', 42, ['.pdf']]) {
    const report = normalizeDoctorReport(payload);
    assert.deepEqual(report.checks, []);
    assert.deepEqual(report.supported_extensions, []);
    assert.equal(report.version, '');
  }
});
