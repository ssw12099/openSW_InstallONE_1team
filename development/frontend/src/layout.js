// Seat-map helpers shared by the layout editor (PC 연결) and the seat map (프로그램 설치).
// A layout is a cols x rows grid seen from above with the 교탁 at the top;
// cells maps a seat number (string) to a cell index (row * cols + col). Empty cells are aisles.
export const LIMITS = { cols: 30, rows: 40 };

// Column patterns per template: null marks an aisle column.
const TEMPLATES = {
  // 왼쪽 벽 줄 · 통로 · 가운데 두 줄(등을 맞댐) · 통로 · 오른쪽 벽 줄, 가로 6칸 · 세로 10줄(PC가 더 많으면 줄을 늘림).
  // Numbers run front to back, line by line.
  four: { lines: 4, columns: [0, 2, 3, 5], cols: 6, minRows: 10, order: 'line' },
  // 양옆 2칸씩: 가로 5칸 중 왼쪽 2칸 · 가운데 통로 · 오른쪽 2칸, 세로 10줄(PC가 더 많으면 줄을 늘림).
  // Numbers run left to right, front row first.
  sides: { lines: 4, columns: [0, 1, 3, 4], cols: 5, minRows: 10, order: 'row' },
};

// Rows grow with the PC count up to LIMITS.rows (4 lines x 40 rows = 160 PCs); seats past that stay unplaced (the tray).
export function templateLayout(kind, seats) {
  const t = TEMPLATES[kind];
  if (!t) throw new Error(`unknown template: ${kind}`);
  const sorted = [...seats].sort((a, b) => a - b);
  const depth = Math.max(1, Math.ceil(sorted.length / t.lines));
  const rows = Math.min(LIMITS.rows, Math.max(t.minRows || 1, depth));
  const cells = {};
  sorted.forEach((seat, index) => {
    const line = t.order === 'line' ? Math.floor(index / depth) : index % t.lines;
    const row = t.order === 'line' ? index % depth : Math.floor(index / t.lines);
    if (row < rows) cells[String(seat)] = row * t.cols + t.columns[line];
  });
  return { cols: t.cols, rows, cells };
}

// The saved map with removed PCs dropped, or the 4-line template when nothing is saved yet.
export function layoutFor(saved, seats) {
  if (!saved) return { ...templateLayout('four', seats), saved: false };
  const present = new Set(seats.map(String));
  const cells = Object.fromEntries(Object.entries(saved.cells).filter(([seat]) => present.has(seat)));
  return { cols: saved.cols, rows: saved.rows, cells, saved: true };
}

export function unplaced(layout, seats) {
  return seats.filter(seat => !(String(seat) in layout.cells)).sort((a, b) => a - b);
}

export function seatAt(layout) {
  return Object.fromEntries(Object.entries(layout.cells).map(([seat, cell]) => [cell, Number(seat)]));
}

// Moves a seat to a cell; a seat already there swaps into the mover's old cell (or back to the tray).
export function placeSeat(layout, seat, cell) {
  const cells = { ...layout.cells };
  const key = String(seat);
  const from = cells[key];
  const other = Object.keys(cells).find(s => cells[s] === cell && s !== key);
  if (other !== undefined) {
    if (from === undefined) delete cells[other];
    else cells[other] = from;
  }
  cells[key] = cell;
  return { ...layout, cells };
}

export function removeSeat(layout, seat) {
  const cells = { ...layout.cells };
  delete cells[String(seat)];
  return { ...layout, cells };
}

// Changing the grid size keeps each seat's row/column; seats that fall outside return to the tray.
export function resizeLayout(layout, cols, rows) {
  const cells = {};
  for (const [seat, cell] of Object.entries(layout.cells)) {
    const row = Math.floor(cell / layout.cols);
    const col = cell % layout.cols;
    if (row < rows && col < cols) cells[seat] = row * cols + col;
  }
  return { ...layout, cols, rows, cells };
}

// [1,2,3,4,7] -> "1~4번, 7번"
export function formatSeats(seats) {
  const sorted = [...new Set(seats)].sort((a, b) => a - b);
  const parts = [];
  for (let i = 0; i < sorted.length; i++) {
    let j = i;
    while (j + 1 < sorted.length && sorted[j + 1] === sorted[j] + 1) j++;
    parts.push(j - i >= 2 ? `${sorted[i]}~${sorted[j]}번` : sorted.slice(i, j + 1).map(s => `${s}번`).join(', '));
    i = j;
  }
  return parts.join(', ');
}
