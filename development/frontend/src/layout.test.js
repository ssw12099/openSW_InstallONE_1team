import assert from 'node:assert/strict';
import test from 'node:test';
import { formatSeats, layoutFor, placeSeat, removeSeat, resizeLayout, seatAt, templateLayout, unplaced } from './layout.js';

const range = n => Array.from({ length: n }, (_, i) => i + 1);

test('4-line template fills 36 seats front to back, line by line, with aisles empty', () => {
  const layout = templateLayout('four', range(36));
  assert.deepEqual([layout.cols, layout.rows], [6, 10]);
  assert.equal(Object.keys(layout.cells).length, 36);
  assert.equal(new Set(Object.values(layout.cells)).size, 36);
  assert.equal(layout.cells['1'], 0);
  assert.equal(layout.cells['9'], 8 * 6);
  assert.equal(layout.cells['10'], 2);
  assert.equal(layout.cells['19'], 3, 'Center lines are adjacent (back to back)');
  assert.equal(layout.cells['28'], 5);
  const used = new Set(Object.values(layout.cells).map(cell => cell % 6));
  assert.deepEqual([...used].sort(), [0, 2, 3, 5]);
});

test('4-line template keeps a 6x10 grid for small labs and grows past 40 PCs', () => {
  assert.deepEqual([templateLayout('four', range(8)).cols, templateLayout('four', range(8)).rows], [6, 10]);
  assert.equal(templateLayout('four', range(44)).rows, 11);
});

test('sides template fills 2 left + 2 right columns row by row in a 5x10 grid', () => {
  const layout = templateLayout('sides', range(14));
  assert.deepEqual([layout.cols, layout.rows], [5, 10]);
  assert.deepEqual([1, 2, 3, 4, 5, 14].map(s => layout.cells[String(s)]), [0, 1, 3, 4, 5, 16]);
  assert.ok(Object.values(layout.cells).every(cell => cell % 5 !== 2), 'Middle column stays an aisle');
  assert.equal(templateLayout('sides', range(36)).rows, 10);
  const many = templateLayout('sides', range(44));
  assert.deepEqual([many.rows, Object.keys(many.cells).length], [11, 44]);
});

test('templates stop at 40 rows; PCs past 160 stay in the unplaced tray', () => {
  for (const kind of ['four', 'sides']) {
    const layout = templateLayout(kind, range(170));
    assert.deepEqual([layout.rows, Object.keys(layout.cells).length], [40, 160], kind);
    assert.equal(unplaced(layout, range(170)).length, 10, kind);
  }
});

test('layoutFor drops removed PCs and reports newly registered ones as unplaced', () => {
  const saved = { cols: 3, rows: 2, cells: { '1': 0, '2': 1, '9': 2 } };
  const layout = layoutFor(saved, [1, 2, 3]);
  assert.equal(layout.saved, true);
  assert.deepEqual(layout.cells, { '1': 0, '2': 1 });
  assert.deepEqual(unplaced(layout, [3, 1, 2]), [3]);
  assert.equal(layoutFor(null, [1, 2]).saved, false);
});

test('placing onto an occupied cell swaps, from the tray it bumps the other seat back', () => {
  const base = { cols: 3, rows: 1, cells: { '1': 0, '2': 1 } };
  assert.deepEqual(placeSeat(base, 1, 1).cells, { '1': 1, '2': 0 });
  assert.deepEqual(placeSeat(base, 3, 0).cells, { '2': 1, '3': 0 });
  assert.deepEqual(removeSeat(base, 2).cells, { '1': 0 });
  assert.deepEqual(seatAt(base), { 0: 1, 1: 2 });
});

test('resizing keeps row/column and returns seats outside the grid to the tray', () => {
  const base = { cols: 4, rows: 2, cells: { '1': 0, '2': 3, '3': 5 } };
  assert.deepEqual(resizeLayout(base, 3, 2).cells, { '1': 0, '3': 4 });
  assert.deepEqual(resizeLayout(base, 4, 1).cells, { '1': 0, '2': 3 });
});

test('formatSeats compresses consecutive runs', () => {
  assert.equal(formatSeats([7, 1, 2, 3, 4]), '1~4번, 7번');
  assert.equal(formatSeats([5, 6]), '5번, 6번');
  assert.equal(formatSeats([]), '');
});
