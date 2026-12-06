import { Monitor } from 'lucide-react';

export default function Monitoring({ devices, onManage }) {
  return <section aria-labelledby="monitoring-title">
    <div className="panel monitoring-summary"><div><h2 id="monitoring-title">실습실 화면</h2><p>화면 전송 기능은 준비 중입니다. 이 표시는 설치용 PC 연결 상태와 별개이며, 연결 상태는 PC 연결 관리에서 확인할 수 있습니다.</p></div><button className="secondary-button" onClick={onManage}>PC 연결 관리</button></div>
    {!devices.length ? <div className="panel empty-state"><Monitor size={32}/><p>실습실을 선택하고 PC를 등록하세요.</p></div> : <div className="monitoring-grid">{devices.map(device => <article className="panel monitoring-card" key={device.id} aria-label={`${device.seat}번 PC 모니터링`}>
      <div className="panel-heading"><h3>{String(device.seat).padStart(2, '0')}번 PC</h3><span className="tag">화면 전송 준비 중</span></div>
      <div className="monitoring-screen"><Monitor size={38} aria-hidden="true"/><span>화면 수신 없음</span></div>
      <p className="muted">{device.host}</p><p className="muted">마지막 화면 수신: 없음</p>
    </article>)}</div>}
  </section>;
}
