import { useEffect, useState } from 'react';
import { LayoutGrid, ArrowUpRight, Check, X } from 'lucide-react';
import { label } from '../api';
import { formatSeats, layoutFor, seatAt, unplaced } from '../layout';

const TONES = [['ok', '준비됨'], ['bad', '확인 필요'], ['busy', '진행 중'], ['off', '점검 전']];
const OK = ['ready', 'installed', 'reused', 'verified_after_review'];
const BAD = ['connection_failed', 'install_failed', 'verification_failed', 'needs_review', 'authentication_failed', 'host_key_failed'];
const BUSY = ['running', 'queued', 'checking'];
const toneOf = status => OK.includes(status) ? 'ok' : BAD.includes(status) ? 'bad' : BUSY.includes(status) ? 'busy' : 'off';

// Read-only classroom map on the install page: pick seats by click or drag and put them into the request.
export default function SeatMap({ devices, saved, mock, onUse, onEdit }) {
  const [closed, setClosed] = useState(() => localStorage.getItem('installone-seat-map-closed') === 'true');
  const [picked, setPicked] = useState([]);
  const [filter, setFilter] = useState(null);
  const [dragging, setDragging] = useState(false);
  useEffect(() => {
    const stop = () => setDragging(false);
    document.addEventListener('mouseup', stop);
    return () => document.removeEventListener('mouseup', stop);
  }, []);
  if (!devices.length) return null;
  function showMap(show) {
    setClosed(!show);
    localStorage.setItem('installone-seat-map-closed', String(!show));
  }
  if (closed) return <button className="secondary-button" onClick={() => showMap(true)}><LayoutGrid size={18}/>좌석 배치도 열기</button>;
  const seats = devices.map(d => d.seat);
  const layout = layoutFor(saved, seats);
  const cellSeat = seatAt(layout);
  const bySeat = Object.fromEntries(devices.map(d => [d.seat, d]));
  const statusOf = d => mock ? 'mock_ready' : d.readiness.status || 'unknown';
  const tone = d => mock ? 'ok' : toneOf(statusOf(d));
  const counts = Object.fromEntries(TONES.map(([key]) => [key, devices.filter(d => tone(d) === key).length]));
  const loose = unplaced(layout, seats);
  function toggle(seat, add) {
    setPicked(current => {
      const on = add ?? !current.includes(seat);
      return on ? [...new Set([...current, seat])] : current.filter(s => s !== seat);
    });
  }
  return <section className="panel seat-map-panel" aria-label="좌석 배치도">
    <div className="panel-heading"><span className="section-icon"><LayoutGrid size={20}/></span><h2>좌석 배치도</h2><span className="count">{devices.length}대</span>
      {!layout.saved && <span className="muted map-note">아직 배치를 저장하지 않아 기본 4줄로 보여 줍니다</span>}
      <button className="text-button" onClick={onEdit}>배치 편집 <ArrowUpRight size={15}/></button>
      <button className="secondary-button" aria-label="좌석 배치도 닫기" onClick={() => showMap(false)}><X size={18}/>닫기</button></div>
    <div className="seat-filters">{TONES.filter(([key]) => counts[key]).map(([key, title]) =>
      <button key={key} className={`tone-${key}`} aria-pressed={filter === key} onClick={() => setFilter(filter === key ? null : key)}>
        {mock && key === 'ok' ? '체험 PC' : title} {counts[key]}</button>)}
      {filter && <button className="text-button" onClick={() => setFilter(null)}>모두 보기</button>}</div>
    <div className="room-front"><span>교탁 (앞)</span></div>
    <div className="room-grid" style={{ gridTemplateColumns: `repeat(${layout.cols}, minmax(54px, 1fr))` }}>
      {Array.from({ length: layout.cols * layout.rows }, (_, cell) => {
        const seat = cellSeat[cell];
        if (!seat) return <div key={cell} className="room-cell" aria-hidden="true"/>;
        const device = bySeat[seat];
        const on = picked.includes(seat);
        return <div key={cell} className="room-cell"><button type="button" aria-pressed={on}
          className={`seat-tile ${tone(device)}${on ? ' picked' : ''}${filter && tone(device) !== filter ? ' dim' : ''}`}
          title={`${seat}번 PC · ${label(statusOf(device))}`}
          onMouseDown={e => { if (e.button !== 0) return; e.preventDefault(); setDragging(true); toggle(seat); }}
          onMouseEnter={() => { if (dragging) toggle(seat, true); }}
          onClick={e => { if (e.detail === 0) toggle(seat); }}>
          {String(seat).padStart(2, '0')}<small>{mock ? '체험' : label(statusOf(device))}</small></button></div>;
      })}
    </div>
    {loose.length > 0 && <p className="muted map-loose">배치도에 아직 놓지 않은 PC: {formatSeats(loose)} <button className="text-button" onClick={onEdit}>배치 편집에서 놓기</button></p>}
    <div className="seat-map-actions" role="status"><span>{picked.length ? `${formatSeats(picked)} PC 선택 (${picked.length}대)` : '자리를 누르거나 끌어서 PC를 고르세요.'}</span>
      <button className="secondary-button" disabled={!picked.length} onClick={() => setPicked([])}>선택 해제</button>
      <button className="primary-button" disabled={!picked.length} onClick={() => { onUse(picked); setPicked([]); }}><Check size={16}/>요청에 넣기</button></div>
  </section>;
}
