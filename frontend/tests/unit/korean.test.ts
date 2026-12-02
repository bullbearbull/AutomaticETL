import assert from 'node:assert/strict';
import { test } from 'node:test';
import { endsWithFinalConsonant, withParticle } from '../../src/lib/korean.ts';

test('withParticle picks the form that fits the last sound', () => {
  assert.equal(withParticle('표 1', '을/를'), '표 1을');
  assert.equal(withParticle('표 2', '을/를'), '표 2를');
  assert.equal(withParticle('표 10', '을/를'), '표 10을');
  assert.equal(withParticle('설정', '은/는'), '설정은');
  assert.equal(withParticle('엑셀·CSV로 DB 만들기', '은/는'), '엑셀·CSV로 DB 만들기는');
  assert.equal(withParticle('"보고서"', '이/가'), '"보고서"가');
  assert.equal(withParticle('HTML', '과/와'), 'HTML과');
  assert.equal(withParticle('autoetl_multi_table_plan.zip', '을/를'), 'autoetl_multi_table_plan.zip을');
  assert.equal(withParticle('안내.pdf', '을/를'), '안내.pdf를');
  assert.equal(withParticle('표.csv', '을/를'), '표.csv를');
  assert.equal(withParticle('문서 글·표 추출', '으로/로'), '문서 글·표 추출로');
  assert.equal(withParticle('엑셀·CSV로 DB 만들기', '으로/로'), '엑셀·CSV로 DB 만들기로');
  assert.equal(withParticle('문서 내용 검색', '으로/로'), '문서 내용 검색으로');
});

test('endsWithFinalConsonant handles empty and symbol-only text', () => {
  assert.equal(endsWithFinalConsonant(''), false);
  assert.equal(endsWithFinalConsonant('   '), false);
  assert.equal(endsWithFinalConsonant('책)'), true);
  assert.equal(withParticle('표 "   """ )]}»」』  ', '은/는'), '표 "   """ )]}»」』  는');
  assert.equal(withParticle('문서 글·표 추출   """ ))]  ', '으로/로'), '문서 글·표 추출   """ ))]  로');
});
