import { useState } from 'react';
import { LayoutGrid, Save, Columns2, Columns3, Inbox } from 'lucide-react';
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
  const [sizes, setSizes] = useState({});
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
  function autoLayout(kind, message) {
    const next = templateLayout(kind, seats);
    const left = seats.length - Object.keys(next.cells).length;
    change(next, message + (left ? ` 세로 줄 한도(${LIMITS.rows}줄)를 넘는 PC ${left}대는 '배치 안 된 PC'에 남겨 두었습니다.` : ''));
  }
  function resize(cols, rows) {
    const next = resizeLayout(current, clamp(cols, LIMITS.cols), clamp(rows, LIMITS.rows));
    const back = Object.keys(current.cells).length - Object.keys(next.cells).length;
    change(next, back ? `칸 밖으로 나간 PC ${back}대를 '배치 안 된 PC'로 옮겼습니다.` : '');
  }
  // Typed text is applied on blur/Enter, so the field can be cleared and "15" never passes through 1 (which would empty the grid).
  function sizeInput(field, max) {
    const commit = () => {
      const text = sizes[field];
      setSizes({});
      if (text === undefined || text.trim() === '' || clamp(text, max) === current[field]) return;
      resize(field === 'cols' ? text : current.cols, field === 'rows' ? text : current.rows);
    };
    return <input type="number" min={1} max={max} value={sizes[field] ?? current[field]}
      onChange={e => setSizes({ ...sizes, [field]: e.target.value })} onBlur={commit}
      onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur(); }}/>;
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
    <p className="muted">실제 강의실처럼 PC를 칸에 놓으세요. 위쪽이 교탁이고 빈칸은 통로로 보입니다. 끌어다 놓거나, PC를 누른 뒤 칸을 누르면 옮겨집니다. 놓인 PC끼리는 자리가 바뀝니다. 자동 배치는 PC가 많으면 세로 줄을 늘려 최대 {LIMITS.rows * 4}대까지 채우고, 넘는 PC는 '배치 안 된 PC'에 남깁니다.</p>
    <div className="layout-toolbar">
      <button className="secondary-button" disabled={busy} onClick={() => autoLayout('four', '4줄 틀(벽 · 통로 · 가운데 두 줄 · 통로 · 벽, 가로 6칸 · 세로 10줄)로 번호순 자동 배치했습니다.')}><Columns3 size={16}/>4줄 자동 배치</button>
      <button className="secondary-button" disabled={busy} onClick={() => autoLayout('sides', '양옆 2칸씩(가로 5칸 · 가운데 통로 · 세로 10줄)으로 번호순 자동 배치했습니다.')}><Columns2 size={16}/>양옆 2칸 자동 배치</button>
      <button className="text-button" disabled={busy} onClick={() => change({ ...current, cells: {} }, '모든 PC를 배치 안 된 PC로 옮겼습니다.')}>모두 빼기</button>
      <label>가로 칸{sizeInput('cols', LIMITS.cols)}</label>
      <label>세로 줄{sizeInput('rows', LIMITS.rows)}</label>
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
