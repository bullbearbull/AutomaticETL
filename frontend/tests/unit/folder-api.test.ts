import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  answerLabels,
  answerQuestion,
  askAiAgain,
  chooseFolder,
  correctDocument,
  correctTable,
  dropAi,
  fetchFolder,
  getAi,
  offerAi,
  openFolder,
  rebuildFolder,
  removeAiFiles,
  retryFiles,
  startAi,
} from '../../src/features/folder/api.ts';
import { folderCopy } from '../../src/features/folder/copy.ts';
import { AppError } from '../../src/lib/errors.ts';

interface Sent {
  url: string;
  method: string | undefined;
  body: unknown;
}

/** A fetch that answers every request the same way and keeps what was sent. */
function server(status: number, answer: unknown) {
  const sent: Sent[] = [];
  const fetchImpl = (async (url: string, init: RequestInit) => {
    sent.push({ url, method: init.method, body: init.body === undefined ? undefined : JSON.parse(String(init.body)) });
    return new Response(JSON.stringify(answer), { status, headers: { 'Content-Type': 'application/json' } });
  }) as typeof fetch;
  return { fetchImpl, sent };
}

test('every request goes to its own address and returns the folder', async () => {
  const view = { folder: '/예시', state: 'ready' };
  const { fetchImpl, sent } = server(200, view);
  const options = { fetchImpl };
  const answers = [
    await fetchFolder(options),
    await answerQuestion('/예시', { id: 'join-1', choice: 'together', name: '매출' }, options),
    await retryFiles('/예시', ['가.pdf'], options),
    await chooseFolder('/다른 폴더', options),
    await openFolder(options),
    await rebuildFolder('/예시', options),
  ];
  for (const answer of answers) assert.deepEqual(answer, view);
  assert.deepEqual(sent, [
    { url: '/api/folder', method: 'GET', body: undefined },
    {
      url: '/api/folder/answer',
      method: 'POST',
      body: { folder: '/예시', id: 'join-1', choice: 'together', name: '매출' },
    },
    { url: '/api/folder/retry', method: 'POST', body: { folder: '/예시', paths: ['가.pdf'] } },
    { url: '/api/folder/choose', method: 'POST', body: { folder: '/다른 폴더' } },
    { url: '/api/folder/open', method: 'POST', body: {} },
    { url: '/api/folder/rebuild', method: 'POST', body: { folder: '/예시' } },
  ]);
});

test('requests about labels and the AI go to their own addresses', async () => {
  const { fetchImpl, sent } = server(200, { folder: '/예시' });
  const options = { fetchImpl };
  await answerLabels('/예시', { 'type-1': 'report' }, options);
  await correctDocument('/예시', { path: '가.pdf', date: 'none' }, options);
  await correctTable('/예시', { table: '매출', column: 'nm', hide: false }, options);
  await offerAi(undefined, options);
  await startAi({ url: 'http://127.0.0.1:1', model: 'small' }, options);
  await getAi('small', options);
  await removeAiFiles(options);
  await dropAi(options);
  await askAiAgain(options);
  assert.deepEqual(
    sent.map(({ url, method, body }) => [url.replace('/api/folder/', ''), method, body]),
    [
      ['answer-labels', 'POST', { folder: '/예시', answers: { 'type-1': 'report' } }],
      ['correct-document', 'POST', { folder: '/예시', path: '가.pdf', date: 'none' }],
      ['correct-table', 'POST', { folder: '/예시', table: '매출', column: 'nm', hide: false }],
      ['offer-ai', 'POST', { url: '' }],
      ['use-ai', 'POST', { url: 'http://127.0.0.1:1', model: 'small' }],
      ['get-ai', 'POST', { model: 'small' }],
      ['remove-ai-files', 'POST', {}],
      ['drop-ai', 'POST', {}],
      ['ask-ai-again', 'POST', {}],
    ],
  );
});

test('a refusal shows the reason the server gave', async () => {
  const { fetchImpl } = server(422, { error: '폴더가 없습니다: /없음' });
  await assert.rejects(chooseFolder('/없음', { fetchImpl }), (error: unknown) => {
    assert.ok(error instanceof AppError);
    assert.equal(error.what, folderCopy.refused.what);
    assert.equal(error.why, '폴더가 없습니다: /없음');
    assert.equal(error.status, 422);
    return true;
  });
});

test('other failures keep the shared error text', async () => {
  const { fetchImpl } = server(500, { error: '내부 오류' });
  await assert.rejects(rebuildFolder('/예시', { fetchImpl }), (error: unknown) => {
    assert.ok(error instanceof AppError);
    assert.notEqual(error.what, folderCopy.refused.what);
    assert.equal(error.status, 500);
    return true;
  });
});
