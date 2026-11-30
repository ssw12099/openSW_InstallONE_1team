import { useEffect, useState } from 'react';
import { api } from '../api';
import App from '../App';

export default function OperatorLogin() {
  const [status, setStatus] = useState(null);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    for (const key of Object.keys(localStorage)) if (key.startsWith('installone-draft:')) localStorage.removeItem(key);
    let active = true;
    const refresh = () => api('/auth/status').then(value => { if (active) setStatus(value); })
      .catch(() => { if (active) setError('서버에 연결하지 못했습니다. 새로고침해 주세요.'); });
    refresh();
    function expired() {
      setStatus(value => ({ ...value, authenticated: false }));
      setPassword('');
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
      await api('/auth/login', { password });
      setPassword(''); setStatus(value => ({ ...value, authenticated: true }));
    } catch (cause) { setError(cause.message); }
    finally { setBusy(false); }
  }
  async function logout() {
    setBusy(true); setError('');
    try { await api('/auth/logout', {}); window.dispatchEvent(new Event('installone-auth-required')); }
    catch (cause) { setError(cause.message); }
    finally { setBusy(false); }
  }
  if (status?.authenticated) return <>
    <div className="operator-bar"><span>관리 담당자</span><button disabled={busy} onClick={logout}>로그아웃</button>
      {error && <span role="alert">{error}</span>}</div><App />
  </>;
  return <main className="operator-login"><section className="panel">
    <p className="eyebrow">InstallONE</p><h1>담당자 로그인</h1>
    <p>로그인하면 실습실 PC와 작업 기록을 관리할 수 있어요.</p>
    {error && <p role="alert">{error}</p>}
    {!status ? <p role="status">서버 연결을 확인하고 있어요…</p> : !status.configured
      ? <p>관리 PC에서 담당자 비밀번호를 먼저 설정해 주세요. 초기 설정은 서버 실행 안내를 확인하세요.</p>
      : <form onSubmit={login}>
        <label htmlFor="operator-password">담당자 비밀번호</label>
        <input id="operator-password" type="password" autoComplete="current-password" required maxLength={128}
          value={password} onChange={event => setPassword(event.target.value)} disabled={busy} />
        <button className="primary-button" type="submit" disabled={busy || !password}>{busy ? '로그인 확인 중…' : '로그인'}</button>
      </form>}
  </section></main>;
}
