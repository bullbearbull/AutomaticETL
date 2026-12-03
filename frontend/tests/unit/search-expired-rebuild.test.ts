import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  isReusableExpiredRebuild,
  type ExpiredRebuild,
} from '../../src/features/search/state.ts';

function rebuild(fileRevision: number, expiredIndexId: string): ExpiredRebuild {
  return { fileRevision, expiredIndexId, promise: Promise.resolve(null) };
}

test('isReusableExpiredRebuild is false when no rebuild is in flight', () => {
  assert.equal(isReusableExpiredRebuild(null, 1, 'idx'), false);
  assert.equal(isReusableExpiredRebuild(undefined, 1, 'idx'), false);
});

test('isReusableExpiredRebuild matches the same revision and expired index only', () => {
  assert.equal(isReusableExpiredRebuild(rebuild(2, 'idx'), 2, 'idx'), true);
  assert.equal(isReusableExpiredRebuild(rebuild(2, 'idx'), 3, 'idx'), false);
  assert.equal(isReusableExpiredRebuild(rebuild(2, 'idx'), 2, 'other'), false);
});
