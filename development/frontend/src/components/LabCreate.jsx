import { useState } from 'react';
import { Plus } from 'lucide-react';

export default function LabCreate({ first, busy, run, onCreate }) {
  const [name, setName] = useState('');
  return <section className="panel">
    <h2>{first ? '먼저 실습실을 만들어 주세요' : '실습실 추가'}</h2>
    {first && <p>등록된 실습실이 없습니다. 이름을 입력하면 PC 등록으로 이어집니다.</p>}
    <form className="inline-form" onSubmit={e => { e.preventDefault(); run(async () => { await onCreate(name); setName(''); }); }}>
      <label>새 실습실 이름<input required maxLength={80} placeholder="예: 공학관 1224호" value={name} onChange={e => setName(e.target.value)}/></label>
      <button className="secondary-button" disabled={busy || !name.trim()}><Plus size={16}/>실습실 추가</button>
    </form>
  </section>;
}
