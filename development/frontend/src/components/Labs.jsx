import { useState } from 'react';
import { api } from '../api';

function LabRow({ lab, count, busy, run, refresh, onManage, onRemoved }) {
  const [name, setName] = useState(lab.name);
  return <article className="panel lab-card">
    <div className="panel-heading"><h2>{lab.name}</h2><span>{count}대 등록됨</span></div>
    <form className="inline-form" onSubmit={e => { e.preventDefault(); run(async () => { await api(`/labs/${lab.id}/rename`, { name }); await refresh(); }); }}>
      <label>실습실 이름<input required maxLength={80} value={name} onChange={e => setName(e.target.value)}/></label>
      <button className="secondary-button" disabled={busy || !name.trim() || name.trim() === lab.name}>이름 저장</button>
    </form>
    <div className="button-group">
      <button className="primary-button" disabled={busy} onClick={() => run(() => onManage(lab.id))}>PC 등록·관리</button>
      <button className="text-button danger" disabled={busy} onClick={() => {
        if (window.confirm(`‘${lab.name}’ 실습실과 PC ${count}대의 등록을 삭제할까요?\n실제 PC와 설치된 프로그램은 변경하지 않습니다. 작업·채팅 기록은 보존됩니다.`)) {
          run(async () => { await api(`/labs/${lab.id}/remove`, {}); await onRemoved(lab.id); await refresh(); });
        }
      }}>실습실 삭제</button>
    </div>
  </article>;
}

export default function Labs({ catalog, busy, run, refresh, onManage, onRemoved, onAdd }) {
  return <>
    {catalog.labs.map(lab => <LabRow key={`${lab.id}:${lab.name}`} lab={lab} count={catalog.devices.filter(d => d.lab_id === lab.id).length} busy={busy} run={run} refresh={refresh} onManage={onManage} onRemoved={onRemoved}/>)}
    {!catalog.labs.length && <section className="panel empty-state"><p>관리할 실습실이 없습니다.</p><button className="secondary-button" onClick={onAdd}>PC 연결에서 실습실 추가</button></section>}
    <p className="muted">삭제한 실습실의 작업·채팅 기록은 작업 내역에서 실습실을 선택해 확인할 수 있습니다. 작업 중이거나 확인이 필요한 PC가 있으면 삭제할 수 없습니다.</p>
  </>;
}
