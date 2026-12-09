import { useState } from 'react';
import { Search, Package, Plus, Check } from 'lucide-react';
import ProgramIcon from './ProgramIcon';
import { api, scopeName } from '../api';
const optionKey = p => JSON.stringify([p.id, p.version]);
const engineName = p => p.engine === 'winget' ? (p.catalog_mode === 'mock' ? 'WinGet (체험)' : 'WinGet') : '공식 설치 파일';

function PythonVersionForm({ profile, busy, run, refresh, onSaved }) {
  const [version, setVersion] = useState(profile.version);
  const [scope, setScope] = useState(profile.scope);
  return <details className="program-version-details"><summary>Python 실습환경 설정 · 버전 추가</summary>
    <p>공식 설치 파일의 버전을 추가하거나 설정을 바꿉니다. 등록한 버전은 자동으로 기본 배포 버전이 됩니다. 다운로드 가능 여부는 실제 설치 때 확인합니다.</p>
    <form className="program-version-form" onSubmit={e => { e.preventDefault(); run(async () => {
      await api('/profile', { version, scope }); await refresh(); onSaved(`Python ${version} 등록 및 배포 버전 설정 완료`);
    }); }}>
      <label>고정 버전<input required pattern="3\.[1-9][0-9]?\.[0-9]{1,2}" value={version} onChange={e => setVersion(e.target.value)}/></label>
      <label>사용 범위<select value={scope} onChange={e => setScope(e.target.value)}><option value="machine">모든 사용자</option><option value="remote_user">원격 관리 계정만</option></select></label>
      <button className="secondary-button" disabled={busy}>등록 및 선택</button>
    </form>
  </details>;
}

function ProgramCard({ group, pythonProfile, busy, run, refresh, onSaved }) {
  const active = group.versions.find(p => p.id === group.active_profile_id && p.version === group.active_version);
  const activeKey = optionKey(active);
  const [draft, setDraft] = useState(activeKey);
  const selected = group.versions.find(p => optionKey(p) === draft) || active;
  const changed = optionKey(selected) !== activeKey;
  return <article className="program-card version-card">
    <span className="section-icon section-icon-program"><ProgramIcon name={group.name} groupId={group.id} packageId={selected.package_id} size={24}/></span>
    <div className="program-card-body">
      <h3>{group.name}</h3><small>등록 버전 {group.versions.length}개</small>
      <label className="program-version-label">배포 버전
        <select aria-label={`${group.name} 배포 버전`} value={optionKey(selected)} disabled={busy} onChange={e => setDraft(e.target.value)}>
          {group.versions.map(p => <option key={optionKey(p)} value={optionKey(p)}>{p.version}{group.id === 'python' ? ` · ${engineName(p)}` : ''}</option>)}
        </select>
      </label>
      {selected.dependencies?.map(d => <p key={d.package_id}>함께 설치: {d.name} · {d.version}</p>)}
      <small>{scopeName(selected.scope)}</small>
      <div className="program-tags">{(selected.builtin || selected.id === 'python-lab') && <span className="tag">기본 제공</span>}<span className="tag">{engineName(selected)}</span></div>
      <div className="program-version-actions"><small>현재 배포: {active.version}{changed ? ' · 저장 필요' : ''}</small>
        <button type="button" className="secondary-button" disabled={busy || !changed} onClick={() => run(async () => {
          await api('/programs/select-version', { group_id: group.id, profile_id: selected.id, version: selected.version });
          await refresh(); onSaved(`${group.name} ${selected.version} 배포 버전 설정 완료`);
        })}>저장</button>
      </div>
      {group.id === 'python' && <PythonVersionForm key={`${pythonProfile.version}:${pythonProfile.scope}`} profile={pythonProfile} busy={busy} run={run} refresh={refresh} onSaved={onSaved}/>}
    </div>
  </article>;
}

export default function Programs({ catalog, devices, busy, run, refresh, onPCs, onInstall }) {
  const [showGuide, setShowGuide] = useState(true);
  const [query, setQuery] = useState('');
  const [items, setItems] = useState(null);
  const [chosen, setChosen] = useState(null);
  const [version, setVersion] = useState('');
  const [scope, setScope] = useState('machine');
  const [aliases, setAliases] = useState('');
  const [requestName, setRequestName] = useState('');
  const [note, setNote] = useState('');
  const [message, setMessage] = useState('');
  const [searchPC, setSearchPC] = useState(devices[0]?.id || '');
  const [versionMessage, setVersionMessage] = useState('');
  const [links, setLinks] = useState({});
  const mock = catalog.server.executor === 'mock';
  if (!catalog.program_groups) return <section className="panel"><h2>프로그램 관리</h2><p>현재 백엔드는 다중 버전을 지원하지 않습니다. 수정된 소스와 화면으로 InstallONE.exe를 다시 빌드하세요.</p></section>;
  return <>
    <section className="panel">
      <div className="panel-heading"><h2>사용할 수 있는 프로그램</h2><span className="count">{catalog.program_groups.length}</span></div>
      <p className="muted">프로그램별로 카드 한 장을 표시합니다. 등록된 버전 중 기본 배포 버전을 선택하고 저장하세요. 새 설치 요청에 적용되며 이미 설치된 PC는 변경하지 않습니다.</p>
      <div className="program-grid">{catalog.program_groups.map(group => <ProgramCard key={JSON.stringify([group.id, group.active_profile_id, group.active_version])} group={group} pythonProfile={catalog.profile} busy={busy} run={run} refresh={refresh} onSaved={setVersionMessage}/>)}</div>
      {versionMessage && <p className="success-note" role="status">{versionMessage}</p>}
    </section>
    <section className="panel">
      <div className="panel-heading"><h2 id="program-search-heading" tabIndex={-1}><Search size={21}/>새 프로그램 찾기</h2><button className="text-button" aria-expanded={showGuide} aria-controls="program-guide" onClick={() => setShowGuide(!showGuide)}>{showGuide ? '안내 접기' : '사용 방법 보기'}</button></div>
      <p className="muted">새 프로그램이나 기존 프로그램의 다른 버전을 검색해 InstallONE에 추가합니다. PC에 이미 설치된 프로그램을 가져오거나 복사하는 기능은 아니에요.</p>
      {showGuide && <div className="setup-grid" id="program-guide">
        <article><span className="step-number">1</span><h3>연결된 PC로 검색하기</h3><p>아래에서 PC 한 대를 선택하고 프로그램 이름을 검색하세요. 선택한 PC가 인터넷의 설치 가능한 프로그램 목록(WinGet)을 검색합니다.</p><p>그 PC에 프로그램이 미리 설치되어 있을 필요는 없어요. PC 연결 준비와 인터넷 연결은 필요합니다.</p><button className="secondary-button" disabled={busy} onClick={onPCs}>PC 연결로 이동</button></article>
        <article><span className="step-number">2</span><h3>프로그램 목록에 등록하기</h3><p>검색 결과에서 제품·버전·사용 범위를 확인한 뒤 등록하세요. 같은 제품의 이전 버전은 보존하고 새 버전을 기본 배포 버전으로 설정합니다.</p><p>검색하거나 등록하는 것만으로 PC에 설치되지는 않습니다.</p></article>
        <article><span className="step-number">3</span><h3>대상 PC에 설치 요청하기</h3><p>프로그램 설치 화면에서 실습실을 선택하고 “1번부터 4번 PC에 VLC 설치해 줘”처럼 요청하세요. 대상과 내용을 확인한 뒤 설치를 시작합니다.</p><p>검색에 사용한 PC와 설치할 PC는 달라도 됩니다.</p><button className="secondary-button" disabled={busy} onClick={onInstall}>프로그램 설치로 이동</button></article>
      </div>}
      {mock && <p className="soft-note">지금은 체험 모드입니다. 검색에는 Git, Visual Studio Code, 7-Zip, VLC 예시만 나오며 실제 PC에는 설치하지 않습니다.</p>}
      {!devices.length && <div className="soft-note">선택한 실습실에 등록된 PC가 없어요. 먼저 PC를 연결하거나 PC가 있는 실습실을 선택하세요. <button className="text-button" disabled={busy} onClick={onPCs}>PC 연결로 이동</button></div>}
      <form className="inline-form" onSubmit={e => { e.preventDefault(); run(async () => { const result = await api('/programs/search', { device_id: searchPC, query }); setItems(result.items); setChosen(null); setMessage(''); }); }}><label className="grow">프로그램 이름<input required minLength={2} maxLength={80} value={query} onChange={e => setQuery(e.target.value)} placeholder="예: Git, Visual Studio Code, VLC"/></label><label>검색에 사용할 PC<select value={searchPC} onChange={e => setSearchPC(e.target.value)}><option value="">PC 선택</option>{devices.map(d => <option key={d.id} value={d.id}>{d.seat}번 PC</option>)}</select></label><button className="primary-button" disabled={busy || !searchPC || query.trim().length < 2}>검색</button></form>
      {items && !items.length && <div className="soft-note">검색 결과가 없어요. 영문 제품명으로 다시 찾거나 아래에 추가 요청을 남겨 주세요.</div>}
      {items?.length > 0 && <div className="search-results">{items.map(item => <button className={chosen?.package_id === item.package_id ? 'selected' : ''} key={item.package_id} disabled={busy} onClick={() => run(async () => { setChosen(null); const result = await api('/programs/search', { device_id: searchPC, query: item.package_id, exact: true }); const selected = result.items[0]; setChosen(selected); setVersion(selected.versions[0]); setAliases(''); })}><ProgramIcon name={item.name} packageId={item.package_id} size={20} fallback={<Package size={20}/>}/><span><strong>{item.name}</strong><small>{item.package_id}</small></span><Plus size={18}/></button>)}</div>}
      {chosen && <form className="register-program" onSubmit={e => { e.preventDefault(); run(async () => { await api('/programs', { name: chosen.name, package_id: chosen.package_id, version, scope, aliases: aliases.split(',').map(s => s.trim()).filter(Boolean) }); await refresh(); setMessage(`${chosen.name}을 등록했습니다. 기본 배포 버전으로 설정했습니다. 이전 등록 버전은 카드에서 다시 선택할 수 있어요.`); setChosen(null); }); }}><h3>{chosen.name} 등록</h3><div className="form-grid"><label>설치할 버전<select value={version} onChange={e => setVersion(e.target.value)}>{chosen.versions.map(v => <option key={v}>{v}</option>)}</select></label><label>누가 사용하나요?<select value={scope} onChange={e => setScope(e.target.value)}><option value="machine">모든 사용자</option><option value="remote_user">원격 관리 계정만</option></select></label><label>다른 이름 (선택)<input value={aliases} onChange={e => setAliases(e.target.value)} placeholder="예: 깃, 버전 관리 도구"/></label></div><p className="muted">이름·배포자·버전과 사용 조건을 확인한 후 등록하세요. 설치 목록과 버전은 자동 확인하며, 프로그램 실행과 학생 계정 사용은 별도 확인이 필요합니다.</p><button className="primary-button" disabled={busy}><Check size={16}/>{mock ? '체험용으로 등록' : '이 프로그램 등록'}</button></form>}
      {message && <p className="success-note" role="status">{message}</p>}
    </section>
    <section className="panel"><h2>목록에 없는 프로그램이 필요한가요?</h2><p className="muted">유료·기관 전용 프로그램도 이름과 용도를 남길 수 있어요. 요청은 이 PC에 저장되며 자동 설치되거나 외부로 전송되지 않습니다.</p><form className="inline-form" onSubmit={e => { e.preventDefault(); run(async () => { await api('/program-requests', { name: requestName, note }); await refresh(); setRequestName(''); setNote(''); setMessage('프로그램 추가 요청을 저장했습니다. 아래 요청 목록에서 확인할 수 있어요.'); }); }}><label>프로그램 이름<input required maxLength={200} value={requestName} onChange={e => setRequestName(e.target.value)} placeholder="예: 한글, SPSS, 학교 전용 프로그램"/></label><label className="grow">용도·원하는 버전 (선택)<input maxLength={1000} value={note} onChange={e => setNote(e.target.value)} placeholder="수업명이나 공식 다운로드 안내"/></label><button className="secondary-button" disabled={busy || !requestName.trim()}>추가 요청 저장</button></form>
      {catalog.program_requests.length > 0 && <div className="request-list">{catalog.program_requests.map(r => <article key={r.id}><div><strong>{r.name}</strong><p>{r.note || '추가 설명 없음'}</p><span className="tag">{r.state === 'registered' ? '프로그램 연결됨' : '등록 검토 대기'}</span></div>{r.state === 'pending' && <div><label>등록한 프로그램과 연결<select value={links[r.id] || ''} onChange={e => setLinks({ ...links, [r.id]: e.target.value })}><option value="">등록 후 선택하세요</option>{catalog.profiles.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label><button className="text-button" disabled={busy || !links[r.id]} onClick={() => run(async () => { await api(`/program-requests/${r.id}/resolve`, { name: links[r.id] }); await refresh(); })}>이 프로그램으로 연결</button></div>}</article>)}</div>}
    </section>

  </>;
}
