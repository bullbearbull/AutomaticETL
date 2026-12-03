import assert from 'node:assert/strict';
import { test } from 'node:test';
import { buildTableGrid } from '../../src/components/DataTable/tableGrid.ts';

test('buildTableGrid preserves standard single-row header layout when no spans exist', () => {
  const grid = buildTableGrid({
    columns: ['이름', '값'],
    rows: [['가', '1']],
  });
  assert.equal(grid.width, 2);
  assert.equal(grid.headerRows, 1);
  assert.equal(grid.headRows.length, 1);
  assert.equal(grid.headRows[0]?.[0]?.text, '이름');
  assert.equal(grid.bodyRows[0]?.[1]?.text, '1');
  assert.deepEqual(grid.copyRows, [
    ['이름', '값'],
    ['가', '1'],
  ]);
});

test('buildTableGrid renders multi-row and col/row-merged thead headers cleanly', () => {
  const grid = buildTableGrid({
    columns: ['Item', 'First Half', 'Second Half'],
    rows: [['Alpha', '80', '90']],
    headerRowCount: 2,
    cells: [
      { row: 0, col: 0, rowSpan: 2, colSpan: 1, text: 'Item', isHeader: true },
      { row: 0, col: 1, rowSpan: 1, colSpan: 2, text: 'Score', isHeader: true },
      { row: 1, col: 1, rowSpan: 1, colSpan: 1, text: 'First Half', isHeader: true },
      { row: 1, col: 2, rowSpan: 1, colSpan: 1, text: 'Second Half', isHeader: true },
      { row: 2, col: 0, rowSpan: 1, colSpan: 1, text: 'Alpha', isHeader: false },
      { row: 2, col: 1, rowSpan: 1, colSpan: 1, text: '80', isHeader: false },
      { row: 2, col: 2, rowSpan: 1, colSpan: 1, text: '90', isHeader: false },
    ],
  });

  assert.equal(grid.width, 3);
  assert.equal(grid.headerRows, 2);
  assert.equal(grid.headRows.length, 2);
  assert.equal(grid.bodyRows.length, 1);
  assert.deepEqual(
    grid.headRows[0]?.map((c) => ({ text: c.text, rowSpan: c.rowSpan, colSpan: c.colSpan, col: c.col })),
    [
      { text: 'Item', rowSpan: 2, colSpan: 1, col: 0 },
      { text: 'Score', rowSpan: 1, colSpan: 2, col: 1 },
    ],
  );
  assert.deepEqual(
    grid.headRows[1]?.map((c) => ({ text: c.text, col: c.col })),
    [
      { text: 'First Half', col: 1 },
      { text: 'Second Half', col: 2 },
    ],
  );
  assert.deepEqual(grid.copyRows, [
    ['Item', 'Score', ''],
    ['', 'First Half', 'Second Half'],
    ['Alpha', '80', '90'],
  ]);
});
