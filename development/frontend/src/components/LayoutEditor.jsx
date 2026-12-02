import { useState } from 'react';
import { LayoutGrid, Save, Columns3, Rows3, Inbox } from 'lucide-react';
import { api } from '../api';
import { LIMITS, layoutFor, placeSeat, removeSeat, resizeLayout, seatAt, templateLayout, unplaced } from '../layout';

const clamp = (value, max) => Math.max(1, Math.min(max, Math.round(Number(value) || 1)));

// Admin editor on the PC 연결 page: drag registered PCs onto the classroom grid. Empty cells are aisles.
export default function LayoutEditor({ lab, devices, saved, busy, run, refresh }) {
  const seats = devices.map(d => d.seat);
  const [layout, setLayout] = useState(() => layoutFor(saved, seats));
  const [dirty, setDirty] = useState(!saved);
  const [held, setHeld] = useState(null);
  const [over, setOver] = useState(null);
  const [note, setNote] = useState('');
  if (!devices.length) return null;
  const present = new Set(seats.map(String));
  const current = { ...layout, cells: Object.fromEntries(Object.entries(layout.cells).filter(([seat]) => present.has(seat))) };
  const cellSeat = seatAt(current);
  const loose = unplaced(current, seats);
  function change(next, message = '') {
    setLayout(next); setDirty(true); setHeld(null); setOver(null); setNote(message);
  }
  function place(seat, cell) {
    change(placeSeat(current, seat, cell), `${seat}번 PC를 ${Math.floor(cell / current.cols) + 1}번째 줄 ${cell % current.cols + 1}번째 칸에 놓았습니다.`);
  }
  function resize(cols, rows) {
    const next = resizeLayout(current, clamp(cols, LIMITS.cols), clamp(rows, LIMITS.rows));
    const back = Object.keys(current.cells).length - Object.keys(next.cells).length;
    change(next, back ? `칸 밖으로 나간 PC ${back}대를 '배치 안 된 PC'로 옮겼습니다.` : '');
  }
  const seatFrom = e => Number(e.dataTransfer.getData('text/plain'));
  function tile(seat, where) {
    return <button type="button" key={seat} draggable className={`seat-tile edit${held === seat ? ' held' : ''}`}
      aria-label={`${seat}번 PC${where === 'tray' ? ' (배치 안 됨)' : ''}`}
      onDragStart={e => { e.dataTransfer.setData('text/plain', String(seat)); e.dataTransfer.effectAllowed = 'move'; }}
      onClick={e => { e.stopPropagation(); setHeld(held === seat ? null : seat); }}>{String(seat).padStart(2, '0')}</button>;
  }
  return <section className="panel layout-editor" aria-label="좌석 배치 편집">
    <div className="panel-heading"><span className="section-icon"><LayoutGrid size={20}/></span><h2>좌석 배치</h2>
      <span className={`layout-state${dirty ? ' unsaved' : ''}`}>{!saved ? '아직 저장하지 않음' : dirty ? '저장하지 않은 변경 있음' : '저장됨'}</span></div>
    <p className="muted">실제 강의실처럼 PC를 칸에 놓으세요. 위쪽이 교탁이고 빈칸은 통로로 보입니다. 끌어다 놓거나, PC를 누른 뒤 칸을 누르면 옮겨집니다. 놓인 PC끼리는 자리가 바뀝니다.</p>
    <div className="layout-toolbar">
      <button className="secondary-button" disabled={busy} onClick={() => change(templateLayout('four', seats), '4줄 틀(벽 · 통로 · 가운데 두 줄 · 통로 · 벽)로 번호순 자동 배치했습니다.')}><Columns3 size={16}/>4줄 자동 배치</button>
      <button className="secondary-button" disabled={busy} onClick={() => change(templateLayout('lecture', seats), '강의형(가로 줄, 가운데 통로)으로 번호순 자동 배치했습니다.')}><Rows3 size={16}/>강의형 자동 배치</button>
      <button className="text-button" disabled={busy} onClick={() => change({ ...current, cells: {} }, '모든 PC를 배치 안 된 PC로 옮겼습니다.')}>모두 빼기</button>
      <label>가로 칸<input type="number" min={1} max={LIMITS.cols} value={current.cols} onChange={e => resize(e.target.value, current.rows)}/></label>
      <label>세로 줄<input type="number" min={1} max={LIMITS.rows} value={current.rows} onChange={e => resize(current.cols, e.target.value)}/></label>
    </div>
    <div className="room-front"><span>교탁 (앞)</span></div>
    <div className="room-grid editing" style={{ gridTemplateColumns: `repeat(${current.cols}, minmax(48px, 1fr))` }}>
      {Array.from({ length: current.cols * current.rows }, (_, cell) => {
        const seat = cellSeat[cell];
        return <div key={cell} className={`room-cell${over === cell ? ' over' : ''}${held && !seat ? ' target' : ''}`}
          onDragOver={e => { e.preventDefault(); if (over !== cell) setOver(cell); }} onDragLeave={() => setOver(null)}
          onDrop={e => { e.preventDefault(); const moving = seatFrom(e); if (moving) place(moving, cell); }}
          onClick={() => { if (held && held !== seat) place(held, cell); }}>{seat ? tile(seat, 'grid') : null}</div>;
      })}
    </div>
    <div className={`layout-tray${held && String(held) in current.cells ? ' target' : ''}`}
      onDragOver={e => e.preventDefault()}
      onDrop={e => { e.preventDefault(); const moving = seatFrom(e); if (moving) change(removeSeat(current, moving), `${moving}번 PC를 배치에서 뺐습니다.`); }}
      onClick={() => { if (held && String(held) in current.cells) change(removeSeat(current, held), `${held}번 PC를 배치에서 뺐습니다.`); }}>
      <strong><Inbox size={16}/>배치 안 된 PC {loose.length}대{loose.length ? ' · 칸으로 끌어다 놓으세요' : ''}</strong>
      {loose.length ? loose.map(seat => tile(seat, 'tray')) : <span className="muted">모든 PC를 배치했습니다.</span>}
    </div>
    {note && <p className="success-note" role="status">{note}</p>}
    <div className="button-group layout-actions">
      <button className="primary-button" disabled={busy || !dirty} onClick={() => run(async () => {
        await api(`/labs/${lab}/layout`, { cols: current.cols, rows: current.rows, cells: current.cells });
        await refresh(); setDirty(false); setNote(loose.length ? `배치를 저장했습니다. 배치 안 된 PC ${loose.length}대는 배치도에 표시되지 않습니다.` : '배치를 저장했습니다.');
      })}><Save size={16}/>배치 저장</button>
      {saved && <button className="secondary-button" disabled={busy || !dirty} onClick={() => { setLayout(layoutFor(saved, seats)); setDirty(false); setHeld(null); setNote('저장된 배치로 되돌렸습니다.'); }}>저장된 배치로 되돌리기</button>}
    </div>
  </section>;
}
