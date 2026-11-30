import { useEffect, useState } from 'react';
import { Download, FileUp, Monitor, Check } from 'lucide-react';
import { api, downloadKit, label, date, parseDeviceCsv, parseDeviceFiles } from '../api';
const blank = { seat: 1, device_uuid: '', host: '', port: 22, credential_id: 'lab', approved_test_vm: false };
export default function Admin({ catalog, lab, devices, busy, run, refresh, onManageLabs }) {
  const [device, setDevice] = useState(blank);
  const [records, setRecords] = useState([]);
  const [trusted, setTrusted] = useState(false);
  const [addresses, setAddresses] = useState([]);
  const [controller, setController] = useState('');
  const [progress, setProgress] = useState('');
  const [setupMode, setSetupMode] = useState('prepare')
  const [showSetup, setShowSetup] = useState(!devices.length);
  const mock = catalog.server.executor === 'mock';
  useEffect(() => { api('/setup').then(data => { setAddresses(data.addresses); setController(data.addresses[0] || ''); }).catch(() => {}); }, []);
  async function saveDevices(items) { await api(`/labs/${lab}/devices`, { devices: items }); await refresh(); }
  async function checkAll() {
    let next = 0, done = 0;
    setProgress(`0 / ${devices.length}대 점검 중`);
    const failures = [];
    await Promise.all(Array.from({ length: Math.min(4, devices.length) }, async () => {
      while (next < devices.length) {
        const current = devices[next++];
        try { await api(`/devices/${current.id}/readiness`, {}); }
        catch { failures.push(current.seat); }
        done++; setProgress(`${done} / ${devices.length}대 점검됨`); await refresh();
      }
    }));
    if (failures.length) throw new Error(`${failures.join(', ')}번 PC 점검 요청을 마치지 못했습니다. 다시 확인해 주세요.`);
  }
  return <>
    <section className="panel"><div className="panel-heading"><h2>{catalog.labs.find(item => item.id === lab)?.name || '실습실을 선택하세요'}</h2><button className="secondary-button" disabled={busy} onClick={onManageLabs}>실습실 이름 변경·삭제</button></div><p>선택한 실습실에 PC를 등록하고, 연결 정보를 수정하거나 등록을 해제할 수 있습니다.</p></section>
    <section className="panel"><div className="panel-heading"><h2>새 PC 연결 · 관리 PC 추가</h2><button className="text-button" onClick={() => setShowSetup(!showSetup)}>{showSetup ? '안내 접기' : '연결 준비하기'}</button></div><p className="muted">준비 도구를 한 번 실행하고 등록 파일을 모아 오면 됩니다. 매번 주소나 계정을 입력하지 않아도 돼요.</p>
      {showSetup && <><div className="setup-grid"><article><span className="step-number">1</span><h3>준비 도구 받기</h3><label>연결 목적<select value={setupMode} disabled={busy} onChange={e => { setSetupMode(e.target.value); setRecords([]); setTrusted(false) }}><option value="prepare">새 실습실 PC 준비</option><option value="add_controller">기존 실습실 PC에 관리 PC 추가</option></select></label><p>관리 PC 주소를 선택하세요. 이 주소는 고정하거나 DHCP 예약으로 유지해 주세요.</p><label>관리 PC 주소<select disabled={busy} value={controller} onChange={e => setController(e.target.value)}>{addresses.map(a => <option key={a}>{a}</option>)}{!addresses.length && <option value="">주소를 찾지 못했어요</option>}</select></label><button className="secondary-button" disabled={busy || mock || !controller} onClick={() => run(() => downloadKit({ controller_ip: controller, mode: setupMode }))}><Download size={16}/>준비 도구 다운로드</button>{mock && <small>실제 연결 모드에서 받을 수 있어요.</small>}</article>
        <article><span className="step-number">2</span><h3>각 PC에서 한 번 실행</h3><p>승인된 테스트 PC에서 압축을 풀고 <strong>Start.cmd</strong>를 관리자 권한으로 실행하세요. 좌석 번호를 입력하면 연결 설정과 PC 정보 수집을 진행합니다.</p><small>{setupMode === 'add_controller' ? '추가할 관리 PC에서 도구를 받으세요. 대상 PC에서는 최초 준비에 사용한 Windows 계정으로 실행합니다. 기존 관리 PC의 연결은 유지됩니다. 등록 파일을 이 관리 PC로 가져오세요.' : '관리 PC에서는 실행하지 마세요. 처음 준비할 때 인터넷이 필요합니다. 기존 원격 연결은 아래 고급 설정을 사용하세요.'}</small></article>
        <article><span className="step-number">3</span><h3>등록 파일 한꺼번에 가져오기</h3><p>각 PC에 만들어진 <strong>pc-번호.json</strong> 파일을 USB로 모아 선택하세요.</p><label className="file-picker"><FileUp size={19}/>PC 파일 선택<input type="file" accept=".json" multiple disabled={busy || !lab || mock} onChange={e => {
          const files = Array.from(e.target.files || []); e.target.value = '';
          if (!files.length) return;
          run(async () => {
            setRecords([]); setTrusted(false);
            if (files.length > 200 || files.reduce((n,f) => n + f.size, 0) > 90000) throw new Error('한 번에 200개, 총 90KB 이하 파일을 선택하세요.');
            setRecords(parseDeviceFiles(await Promise.all(files.map(f => f.text()))));
          });
        }}/></label></article></div>
        {records.length > 0 && <div className="import-preview"><h3>{records.length}대 등록 준비</h3><p>{records.map(r => `${r.seat}번 (${r.host})`).join(' · ')}</p><label className="checkbox"><input type="checkbox" checked={trusted} onChange={e => setTrusted(e.target.checked)}/>내가 준비한 PC에서 직접 가져온 파일입니다. 이 PC들의 연결 키를 신뢰합니다.</label><button className="primary-button" disabled={busy || !trusted || !lab} onClick={() => run(async () => { await api(`/labs/${lab}/enroll`, { devices: records, trusted_files: trusted }); await refresh(); setRecords([]); setProgress('등록 완료. 아래에서 전체 연결을 확인하세요.'); })}>선택한 실습실에 {records.length}대 등록</button></div>}
        <div className="soft-note">{setupMode === 'add_controller' ? '이 관리 PC의 공개키와 주소를 추가합니다. SSH 설정과 기존 키·주소는 유지합니다. 여러 관리 PC에서 같은 실습실 PC에 동시에 설치 작업을 실행하지 마세요. 작업 기록은 관리 PC마다 따로 저장됩니다.' : '준비 도구는 Windows 연결 기능·키·방화벽·WinGet 모듈을 설정합니다. 각 실습실 PC에서 처음 한 번 실행하세요.'}</div></>}
    </section>
    <details className="panel advanced"><summary>기존 PC 목록을 CSV로 일괄 등록</summary><p>헤더 없이 좌석,UUID,IPv4,포트,연결별칭,true/false 순서입니다. 기존 SSH 연결이 준비된 PC를 한 번에 등록하며, 연결 설정 자체는 변경하지 않습니다.</p><label>CSV 파일<input type="file" accept=".csv" disabled={busy || !lab} onChange={e => { const file = e.target.files[0]; e.target.value=''; if (file) run(async () => { if (file.size > 90000) throw new Error('90KB 이하 CSV 파일을 선택하세요.'); await saveDevices(parseDeviceCsv(await file.text())); setProgress('CSV 등록 완료. 전체 연결 확인을 눌러 주세요.'); }); }}/></label></details>
    <section className="panel"><div className="panel-heading"><h2><Monitor size={21}/>등록한 PC {devices.length}대</h2><button className="primary-button" disabled={busy || !devices.length} onClick={() => run(checkAll)}><Check size={17}/>{busy ? '점검 중…' : '전체 연결 확인'}</button></div>{progress && <p className="success-note" role="status">{progress}</p>}
      <div className="table-wrap"><table><thead><tr><th>PC</th><th>연결 상태</th><th>최근 확인</th><th>관리</th></tr></thead><tbody>{devices.map(d => <tr key={d.id}><td><strong>{d.seat}번 PC</strong><small>{d.host}</small></td><td><span className={`status ${d.readiness.status || 'unknown'}`}>{label(d.readiness.status || 'unknown')}</span><small>{d.readiness.message}</small></td><td>{date(d.readiness.checked)}</td><td><div className="button-group"><button className="text-button" disabled={busy} onClick={() => run(async () => { await api(`/devices/${d.id}/readiness`, {}); await refresh(); })}>다시 확인</button><button className="text-button" disabled={busy} onClick={() => { setDevice(Object.fromEntries(Object.keys(blank).map(k => [k,d[k]]))); document.getElementById('manual-connection').open = true; document.getElementById('manual-connection').scrollIntoView({ behavior: 'smooth' }); }}>수정</button><button className="text-button danger" disabled={busy} onClick={() => { if (window.confirm(`${d.seat}번 PC 등록을 해제할까요? 설치 내역은 보존됩니다.`)) run(async () => { await api(`/devices/${d.id}/remove`, {}); await refresh(); }); }}>해제</button></div></td></tr>)}{!devices.length && <tr><td colSpan={4} className="empty-state">아직 등록된 PC가 없습니다.</td></tr>}</tbody></table></div>
    </section>
    <details className="panel advanced" id="manual-connection"><summary>기존 원격 연결 사용 · PC 정보 직접 수정</summary><p>이미 SSH 연결이 준비된 PC용입니다. 접속 계정·개인 키·known_hosts는 로컬 .env의 자격 별칭에 한 번 설정합니다. 자세한 안내는 development/VM_TEST.md를 참고하세요.</p><form onSubmit={e => { e.preventDefault(); run(() => saveDevices([device])); }}><div className="form-grid">{[['seat','좌석 번호','number'],['device_uuid','장치 UUID','text'],['host','PC IPv4 주소','text'],['port','포트','number'],['credential_id','연결 별칭','text']].map(([key,title,type]) => <label key={key}>{title}<input required type={type} value={device[key]} onChange={e => setDevice({ ...device, [key]: type === 'number' ? Number(e.target.value) : e.target.value })}/></label>)}</div><label className="checkbox"><input type="checkbox" checked={device.approved_test_vm} onChange={e => setDevice({ ...device, approved_test_vm: e.target.checked })}/>승인된 테스트 PC입니다.</label><button className="secondary-button" disabled={busy || !lab}>PC 정보 저장</button></form></details>
  </>;
}
