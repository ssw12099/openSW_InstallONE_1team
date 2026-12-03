import { useEffect, useRef, useState } from 'react';
import { LogOut, UserRound } from 'lucide-react';
import { api } from '../api';
import App from '../App';

let setupToken = new URLSearchParams(window.location.hash.slice(1)).get('setup') || '';
if (setupToken) window.history.replaceState(null, '', window.location.pathname + window.location.search);

export default function OperatorLogin() {
  const [status, setStatus] = useState(null);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [currentPassword, setCurrentPassword] = useState('');
  const [visible, setVisible] = useState(false);
  const [notice, setNotice] = useState('');
  const passwordDialog = useRef(null);
  const mode = status?.mode === 'ssh' ? '실제 운영' : '체험';
  useEffect(() => {
    for (const key of Object.keys(localStorage)) if (key.startsWith('installone-draft:')) localStorage.removeItem(key);
    let active = true;
    const refresh = () => api('/auth/status').then(value => {
      if (!active) return;
      if (!value.configured) {
        for (const key of Object.keys(localStorage)) if (key.startsWith('installone-')) localStorage.removeItem(key);
      }
      setStatus(value);
    })
      .catch(() => { if (active) setError('서버에 연결하지 못했습니다. 새로고침해 주세요.'); });
    refresh();
    function expired() {
      setStatus(value => ({ ...value, authenticated: false }));
      setPassword('');
      setConfirmation(''); setCurrentPassword(''); setVisible(false);
      for (const key of Object.keys(localStorage)) if (key.startsWith('installone-')) localStorage.removeItem(key);
      refresh();
    }
    window.addEventListener('installone-auth-required', expired);
    return () => { active = false; window.removeEventListener('installone-auth-required', expired); };
  }, []);
  async function login(event) {
    event.preventDefault(); setBusy(true); setError('');
    try {
      await api('/auth/status');
      if (!status.configured) {
        if (password !== confirmation) throw new Error('두 비밀번호가 다릅니다. 다시 확인해 주세요.');
        await api('/auth/setup', { password, confirmation }, { 'X-InstallONE-Setup': setupToken });
        setupToken = '';
      } else await api('/auth/login', { password });
      setPassword(''); setConfirmation(''); setVisible(false); setNotice('');
      setStatus(value => ({ ...value, configured: true, authenticated: true }));
    } catch (cause) { setError(cause.message); }
    finally { setBusy(false); }
  }
  async function logout() {
    setBusy(true); setError('');
    try { await api('/auth/logout', {}); window.dispatchEvent(new Event('installone-auth-required')); }
    catch (cause) { setError(cause.message); }
    finally { setBusy(false); }
  }
  async function changePassword(event) {
    event.preventDefault(); setBusy(true); setError('');
    try {
      await api('/auth/password', { current_password: currentPassword, password, confirmation });
      setNotice('비밀번호를 변경했어요. 새 비밀번호로 로그인해 주세요.');
      window.dispatchEvent(new Event('installone-auth-required'));
    } catch (cause) { setError(cause.message); }
    finally { setBusy(false); }
  }
  function closePassword() {
    passwordDialog.current.close(); setPassword(''); setCurrentPassword(''); setConfirmation(''); setVisible(false); setError('');
  }
  if (status?.authenticated) return <>
    {error && <div className="operator-error" role="alert">{error}</div>}
    <App operatorControls={<div className="operator-controls"><button className="secondary-button operator-account" onClick={() => { setError(''); passwordDialog.current.showModal(); }}><UserRound size={15} aria-hidden="true"/>계정</button><button className="secondary-button operator-logout" disabled={busy} onClick={logout}><LogOut size={15} aria-hidden="true"/>로그아웃</button></div>}/>
    <dialog className="operator-dialog" ref={passwordDialog} aria-labelledby="password-title" onCancel={event => { event.preventDefault(); if (!busy) closePassword(); }}>
      <h2 id="password-title">{mode} 비밀번호 변경</h2>
      <p>변경하면 {mode}의 로그인 상태가 종료돼요. 다른 모드의 비밀번호는 바뀌지 않습니다.</p>
      <form onSubmit={changePassword}>
        <label htmlFor="current-password">현재 비밀번호</label>
        <input id="current-password" type="password" autoComplete="current-password" required maxLength={128} disabled={busy} value={currentPassword} onChange={event => setCurrentPassword(event.target.value)}/>
        <label htmlFor="new-password">새 비밀번호</label>
        <input id="new-password" type={visible ? 'text' : 'password'} autoComplete="new-password" required minLength={12} maxLength={128} disabled={busy} value={password} onChange={event => setPassword(event.target.value)} aria-describedby="new-password-help"/>
        <small id="new-password-help">12자 이상으로, 기억하기 쉬운 긴 문장을 사용해도 좋아요.</small>
        <label htmlFor="new-password-confirm">새 비밀번호 다시 입력</label>
        <input id="new-password-confirm" type={visible ? 'text' : 'password'} autoComplete="new-password" required minLength={12} maxLength={128} disabled={busy} value={confirmation} onChange={event => setConfirmation(event.target.value)}/>
        <label className="password-visibility"><input type="checkbox" checked={visible} onChange={event => setVisible(event.target.checked)}/>비밀번호 표시</label>
        {error && <p role="alert">{error}</p>}
        <div className="password-actions"><button className="secondary-button" type="button" disabled={busy} onClick={closePassword}>취소</button><button className="primary-button" disabled={busy || password !== confirmation}>{busy ? '변경 중…' : '비밀번호 변경'}</button></div>
      </form>
    </dialog>
  </>;
  return <main className="operator-login"><section className="panel">
    <p className="eyebrow">InstallONE · {status ? mode : '연결 확인'}</p><h1>{status && !status.configured ? `${mode} 담당자 비밀번호 설정` : '담당자 로그인'}</h1>
    <p>{status && !status.configured ? `${mode}에서 사용할 비밀번호를 정해 주세요. 체험과 실제 운영의 비밀번호·로그인은 별도로 관리됩니다.` : `${mode} 비밀번호로 로그인하면 실습실 PC와 작업 기록을 관리할 수 있어요.`}</p>
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
    {!status ? <p role="status">서버 연결을 확인하고 있어요…</p> : !status.configured && !setupToken
      ? <p>서버를 시작할 때 자동으로 열린 설정 화면을 사용해 주세요. 그 화면을 닫았다면 서버를 종료하고 다시 시작하면 돼요.</p>
      : <form onSubmit={login}>
        <label htmlFor="operator-password">담당자 비밀번호</label>
        <input id="operator-password" type={visible ? 'text' : 'password'} autoComplete={status.configured ? 'current-password' : 'new-password'} required minLength={status.configured ? 1 : 12} maxLength={128} aria-describedby="password-help"
          value={password} onChange={event => setPassword(event.target.value)} disabled={busy} />
        {!status.configured && <>
          <small id="password-help">12자 이상으로 입력해 주세요. 기억하기 쉬운 긴 문장도 좋아요. 다른 곳에서 쓰는 비밀번호는 피해 주세요.</small>
          <label htmlFor="operator-confirmation">비밀번호 다시 입력</label>
          <input id="operator-confirmation" type={visible ? 'text' : 'password'} autoComplete="new-password" required minLength={12} maxLength={128} value={confirmation} onChange={event => setConfirmation(event.target.value)} disabled={busy}/>
          {confirmation && password !== confirmation && <small role="status">두 비밀번호가 아직 달라요.</small>}
        </>}
        <label className="password-visibility"><input type="checkbox" checked={visible} onChange={event => setVisible(event.target.checked)}/>비밀번호 표시</label>
        <button className="primary-button" type="submit" disabled={busy || !password || (!status.configured && (password.length < 12 || password !== confirmation))}>{busy ? '확인 중…' : status.configured ? '로그인' : '설정하고 시작하기'}</button>
        <small {...(status.configured ? {id: 'password-help'} : {})}>이 브라우저에서 8시간 동안 유지돼요. 새로고침하거나 서버를 다시 시작해도 유지되며, 로그아웃하면 종료돼요.</small>
      </form>}
  </section></main>;
}
