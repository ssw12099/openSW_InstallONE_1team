import { useEffect, useRef, useState } from 'react';
import { FileUp, Monitor, Check } from 'lucide-react';
import { api, label, date, parseDeviceCsv, parseDeviceFiles, registeredTargets, checkConnections } from '../api';
const blank = { seat: 1, device_uuid: '', host: '', port: 22, credential_id: 'lab', approved_test_vm: false };
export default function Admin({ catalog, lab, devices, busy, run, refresh, onManageLabs }) {
  const [device, setDevice] = useState(blank);
  const [records, setRecords] = useState([]);
  const [trusted, setTrusted] = useState(false);
  const [progress, setProgress] = useState('');
  const [showSetup, setShowSetup] = useState(!devices.length);
  const [registration, setRegistration] = useState(null);
  const registrationNotice = useRef(null);
  const mock = catalog.server.executor === 'mock';
  useEffect(() => {
    if (!registration) return;
    registrationNotice.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    if (registration.kind !== 'pending') registrationNotice.current?.focus({ preventScroll: true });
  }, [registration]);
  async function readFiles(files) {
    setRecords([]); setTrusted(false);
    setRegistration({ kind: 'pending', text: '등록 파일을 확인하고 있어요…' });
    try {
      if (files.length > 200 || files.reduce((n,f) => n + f.size, 0) > 90000) throw new Error('한 번에 200개, 총 90KB 이하 파일을 선택하세요.');
      setRecords(parseDeviceFiles(await Promise.all(files.map(f => f.text()))));
      setRegistration(null);
    } catch (cause) { setRegistration({ kind: 'error', text: cause.message }); }
  }
  async function registerFiles() {
    setRegistration({ kind: 'pending', text: `${records.length}대의 등록 결과를 반영하고 있어요…` });
    let saved = false;
    try {
      await api(`/labs/${lab}/enroll`, { devices: records, trusted_files: trusted });
      saved = true;
      setRecords([]); setTrusted(false);
      const current = await refresh();
      const targets = registeredTargets(current, lab, records);
      setRegistration({ kind: 'pending', text: '등록을 완료했습니다. 첫 연결을 자동으로 확인하고 있어요…' });
      const result = await checkAll(targets);
      setRegistration({ kind: result.failed.length ? 'error' : 'success', text: targets.length
        ? `등록 완료 · 연결 확인 ${result.ready}대${result.failed.length ? ` · 확인 필요 ${result.failed.length}대. 아래 결과에서 다시 확인할 수 있습니다.` : '. 바로 프로그램 설치를 요청할 수 있습니다.'}`
        : '접근권한 회수 결과를 반영했습니다.' });
    } catch (cause) {
      setRegistration({ kind: 'error', text: saved ? '등록은 완료했지만 첫 연결 확인 또는 목록 갱신을 마치지 못했습니다. 새로고침 후 아래에서 다시 확인해 주세요.' : cause.message });
    }
  }
  async function saveDevices(items) {
    await api(`/labs/${lab}/devices`, { devices: items });
    await checkAll(registeredTargets(await refresh(), lab, items));
  }
  async function checkAll(targets = devices) {
    const result = await checkConnections(targets, ({ done, total, ready }) => setProgress(`${done} / ${total}대 점검됨 · 연결 확인 ${ready}대`));
    await refresh();
    if (result.failed.length) setProgress(`연결 확인 ${result.ready}대 · 확인 필요: ${result.failed.join(', ')}번 PC. 아래 결과를 확인하세요.`);
    return result;
  }
  return <>
    <section className="panel"><div className="panel-heading"><h2>{catalog.labs.find(item => item.id === lab)?.name || '실습실을 선택하세요'}</h2><button className="secondary-button" disabled={busy} onClick={onManageLabs}>실습실 이름 변경·삭제</button></div><p>선택한 실습실에 PC를 등록하고, 연결 정보를 수정하거나 등록을 해제할 수 있습니다.</p></section>
    <section className="panel"><div className="panel-heading"><h2>새 PC 연결 · 관리 PC 추가</h2><button className="text-button" onClick={() => setShowSetup(!showSetup)}>{showSetup ? '안내 접기' : '연결 준비하기'}</button></div><p className="muted">준비 도구를 한 번 실행하고 등록 파일을 모아 오면 됩니다. 매번 주소나 계정을 입력하지 않아도 돼요.</p>
      {showSetup && <><div className="setup-grid"><article><span className="step-number">1</span><h3>EXE에서 연결 준비</h3><p>실제 운영을 처음 시작하면 <strong>연결 준비 → HAI-GPT 연결 → 시작</strong> 순서로 안내합니다. PC를 추가할 때는 InstallONE 실행 창의 <strong>연결 준비·접근키</strong>를 여세요.</p><p>키를 만들거나 선택하고, 연결 목적과 관리 PC 주소를 골라 <strong>준비 도구 ZIP 저장</strong>을 누르세요.</p><small>키 생성·공개키 저장·교체·회수는 EXE에서 관리합니다. 체험 모드는 실제 PC를 준비하지 않습니다.</small></article>
        <article><span className="step-number">2</span><h3>각 PC에서 한 번 실행</h3><p>승인된 대상 PC에서 ZIP 전체를 풀고 <strong>InstallONE-PC-Setup.exe</strong>를 관리자 권한으로 실행하세요. 좌석 번호와 변경 내용을 확인하고 진행합니다.</p><small>관리 PC에서는 실행하지 마세요. 기존 PC에 관리 PC를 추가할 때는 최초 준비를 실행한 Windows 계정에서 실행합니다.</small></article>
        <article><span className="step-number">3</span><h3>등록 파일 한꺼번에 가져오기</h3><p>각 PC에 만들어진 <strong>pc-번호.json</strong> 파일을 USB로 모아 선택하세요.</p><label className="file-picker"><FileUp size={19}/>PC 파일 선택<input type="file" accept=".json" multiple disabled={busy || !lab || mock} onChange={e => {
          const files = Array.from(e.target.files || []); e.target.value = '';
          if (!files.length) return;
          run(() => readFiles(files));
        }}/></label></article></div>
        {records.length > 0 && <div className="import-preview"><h3>{records.length}대 등록 준비</h3><p>{records.map(r => `${r.seat}번 (${r.host})`).join(' · ')}</p><label className="checkbox"><input type="checkbox" checked={trusted} disabled={busy} onChange={e => setTrusted(e.target.checked)}/>내가 준비한 PC에서 직접 가져온 파일입니다. 이 PC들의 연결 키를 신뢰합니다.</label><button className="primary-button" disabled={busy || !trusted || !lab} aria-describedby={registration ? 'registration-result' : undefined} onClick={() => run(registerFiles)}>{registration?.kind === 'pending' ? '등록 중…' : `선택한 실습실에 ${records.length}대 등록`}</button></div>}
        {registration && <div id="registration-result" ref={registrationNotice} tabIndex={-1} className={registration.kind === 'error' ? 'error-box' : 'success-note'} role={registration.kind === 'error' ? 'alert' : 'status'}>{registration.text}</div>}
        <div className="soft-note">준비 도구는 대상 PC의 연결 설정을 변경합니다. 여러 관리 PC에서 같은 대상 PC에 동시에 설치 작업을 실행하지 마세요. 키 교체·회수 후에도 결과 파일을 직접 가져와 등록하세요.</div></>}
    </section>
    <details className="panel advanced"><summary>기존 PC 목록을 CSV로 일괄 등록</summary><p>헤더 없이 좌석,UUID,IPv4,포트,연결별칭,true/false 순서입니다. 기존 SSH 연결이 준비된 PC를 한 번에 등록하며, 연결 설정 자체는 변경하지 않습니다.</p><label>CSV 파일<input type="file" accept=".csv" disabled={busy || !lab} onChange={e => { const file = e.target.files[0]; e.target.value=''; if (file) run(async () => { if (file.size > 90000) throw new Error('90KB 이하 CSV 파일을 선택하세요.'); await saveDevices(parseDeviceCsv(await file.text())); }); }}/></label></details>
    <section className="panel"><div className="panel-heading"><h2><Monitor size={21}/>등록한 PC {devices.length}대</h2><button className="primary-button" disabled={busy || !devices.length} onClick={() => run(checkAll)}><Check size={17}/>{busy ? '점검 중…' : '전체 연결 확인'}</button></div>{progress && <p className="success-note" role="status">{progress}</p>}
      <div className="table-wrap"><table><thead><tr><th>PC</th><th>연결 상태</th><th>최근 확인</th><th>관리</th></tr></thead><tbody>{devices.map(d => <tr key={d.id}><td><strong>{d.seat}번 PC</strong><small>{d.host}</small></td><td><span className={`status ${d.readiness.status || 'unknown'}`}>{label(d.readiness.status || 'unknown')}</span><small>{d.readiness.message}</small></td><td>{date(d.readiness.checked)}</td><td><div className="button-group"><button className="text-button" disabled={busy} onClick={() => run(async () => { await api(`/devices/${d.id}/readiness`, {}); await refresh(); })}>다시 확인</button><button className="text-button" disabled={busy} onClick={() => { setDevice(Object.fromEntries(Object.keys(blank).map(k => [k,d[k]]))); document.getElementById('manual-connection').open = true; document.getElementById('manual-connection').scrollIntoView({ behavior: 'smooth' }); }}>수정</button><button className="text-button danger" disabled={busy} onClick={() => { if (window.confirm(`${d.seat}번 PC 등록을 해제할까요? 설치 내역은 보존됩니다.`)) run(async () => { await api(`/devices/${d.id}/remove`, {}); await refresh(); }); }}>해제</button></div></td></tr>)}{!devices.length && <tr><td colSpan={4} className="empty-state">아직 등록된 PC가 없습니다.</td></tr>}</tbody></table></div>
    </section>
    <details className="panel advanced" id="manual-connection"><summary>기존 원격 연결 사용 · PC 정보 직접 수정</summary><p>이미 SSH 연결이 준비된 PC용입니다. 접속 계정·개인 키·known_hosts는 로컬 .env의 자격 별칭에 한 번 설정합니다. 자세한 안내는 development/VM_TEST.md를 참고하세요.</p><form onSubmit={e => { e.preventDefault(); run(() => saveDevices([device])); }}><div className="form-grid">{[['seat','좌석 번호','number'],['device_uuid','장치 UUID','text'],['host','PC IPv4 주소','text'],['port','포트','number'],['credential_id','연결 별칭','text']].map(([key,title,type]) => <label key={key}>{title}<input required type={type} value={device[key]} onChange={e => setDevice({ ...device, [key]: type === 'number' ? Number(e.target.value) : e.target.value })}/></label>)}</div><label className="checkbox"><input type="checkbox" checked={device.approved_test_vm} onChange={e => setDevice({ ...device, approved_test_vm: e.target.checked })}/>승인된 테스트 PC입니다.</label><button className="secondary-button" disabled={busy || !lab}>PC 정보 저장</button></form></details>
  </>;
}
