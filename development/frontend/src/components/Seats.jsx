import { Monitor, ArrowUpRight } from 'lucide-react';
import { label, date } from '../api';
// Sidebar summary only; the seat-by-seat view is the SeatMap panel below the request.
export default function Seats({ devices, mock, onManage }) {
  const counts = {};
  for (const d of devices) {
    const key = mock ? 'mock_ready' : d.readiness.status || 'unknown';
    counts[key] = (counts[key] || 0) + 1;
  }
  return <aside className="panel seat-panel"><div className="panel-heading"><h2>우리 실습실 PC</h2><span className="count">{devices.length}</span></div><p className="muted">{mock ? '체험용 PC로 설치 흐름을 살펴보세요.' : '최근 연결 점검 결과입니다.'}</p>
    {!devices.length && <div className="empty-state"><Monitor size={32}/><p>먼저 실습실 PC를 연결해 주세요.</p></div>}
    {devices.length > 0 && <div className="seat-summary">{Object.entries(counts).map(([status, count]) => <div key={status}><span className={`status ${status}`}>{mock ? '체험 PC' : label(status)}</span><strong>{count}대</strong></div>)}
      <p className="muted">자리별 상태는 아래 좌석 배치도에서 확인하세요.</p></div>}
    <button className="secondary-button wide" onClick={onManage}>PC 연결 관리<ArrowUpRight size={16}/></button>
    {!mock && <details><summary>최근 점검 정보</summary>{devices.map(d => <p key={d.id}>{d.seat}번 · {date(d.readiness.checked)}<br/>{d.readiness.message || '아직 점검하지 않았습니다.'}</p>)}</details>}
    <div className="aside-tip"><strong>연결은 처음 한 번만</strong><p>등록한 PC는 저장됩니다. 다음 수업에는 프로그램만 요청하세요.</p></div>
  </aside>;
}
