
import { useEffect, useState } from 'react';
import {
  Monitor,
  Maximize2,
  Minimize2,
  Play,
  Square,
  Copy,
  X,
  ShieldCheck,
} from 'lucide-react';
import { api, date } from '../api';
import './Monitoring.css';

const STATUS_LABELS = {
  connected: '수신 중',
  disconnected: '미연결',
  unauthorized: '권한 없음',
  error: '수신 오류',
};

function psQuote(value) {
  return "'" + String(value).replace(/'/g, "''") + "'";
}

function agentCommand(session) {
  return [
    '# 신규 에이전트 압축을 해제한 폴더에서 실행하세요.',
    [
      '.\\.venv\\Scripts\\python.exe monitor_agent.py',
      '--device-id ' + psQuote(session.device_id),
      '--device-uuid ' + psQuote(session.device_uuid),
      '--revision ' + psQuote(session.revision),
      '--cert monitor-cert.pem',
    ].join(' '),
  ].join('\n');
}

function Screen({
  device,
  info,
  expanded,
  enabled,
  busy,
  onExpand,
  onStart,
  onStop,
}) {
  const [failedFrame, setFailedFrame] = useState(null);

  const status =
    enabled && device.approved_test_vm !== true
      ? 'unauthorized'
      : info?.status || 'disconnected';

  const frameKey = info?.captured_at || '';

  const hasFrame =
    info?.has_frame &&
    status !== 'unauthorized' &&
    failedFrame !== frameKey;

  const imageUrl =
    `/api/monitoring/image/${encodeURIComponent(device.id)}` +
    `?v=${encodeURIComponent(frameKey)}`;

  const approved = device.approved_test_vm === true;

  return (
    <article className="panel monitoring-card">
      <div className="panel-heading">
        <h3>
          {String(device.seat).padStart(2, '0')}번 PC
        </h3>

        <span className={`monitor-status ${status}`}>
          {STATUS_LABELS[status] || '확인 필요'}
        </span>
      </div>

      <button
        type="button"
        className="monitoring-screen monitor-preview"
        onClick={onExpand}
        aria-label={`${device.seat}번 PC ${
          expanded ? '축소' : '확대'
        }`}
      >
        {hasFrame ? (
          <img
            src={imageUrl}
            alt={`${device.seat}번 PC 화면`}
            onError={() => setFailedFrame(frameKey)}
            draggable={false}
          />
        ) : (
          <>
            <Monitor size={38} aria-hidden="true" />
            <span>화면 수신 없음</span>
          </>
        )}

        {hasFrame && status === 'disconnected' && (
          <span className="monitor-stale">
            연결 끊김 · 마지막 수신 화면
          </span>
        )}

        <span className="monitor-expand">
          {expanded
            ? <Minimize2 size={17} />
            : <Maximize2 size={17} />}
        </span>
      </button>

      <p className="muted">{device.host}</p>

      <p className="muted">
        마지막 화면 수신: {
          info?.captured_at
            ? date(info.captured_at)
            : '없음'
        }
      </p>

      <div className="monitor-card-actions">
        <button
          type="button"
          className="secondary-button monitor-start-button"
          disabled={!enabled || !approved || busy}
          onClick={() => onStart(device)}
        >
          <Play size={14} />
          {status === 'connected'
            ? '토큰 재발급'
            : '모니터링 시작'}
        </button>

        <button
          type="button"
          className="secondary-button monitor-stop-button"
          disabled={!enabled || busy}
          onClick={() => onStop(device)}
        >
          <Square size={14} />
          종료
        </button>
      </div>

      {!approved && (
        <p className="monitor-warning">
          승인된 테스트 PC만 사용할 수 있습니다.
        </p>
      )}
    </article>
  );
}

function SessionPanel({ session, onClose }) {
  const [remaining, setRemaining] = useState(
    Math.max(
      0,
      session.expires_in
    )
  );

  const [notice, setNotice] = useState('');

  useEffect(() => {
    const timer = setInterval(() => {
      setRemaining(
        Math.max(
          0,
          Math.ceil(
            (session.expiresAt - Date.now()) / 1000
          )
        )
      );
    }, 1000);

    return () => clearInterval(timer);
  }, [session.expiresAt]);

  const expired = remaining <= 0;

  const minutes = String(
    Math.floor(remaining / 60)
  ).padStart(2, '0');

  const seconds = String(
    remaining % 60
  ).padStart(2, '0');

  async function copyText(value, label) {
    try {
      await navigator.clipboard.writeText(value);
      setNotice(`${label} 복사 완료`);
    } catch {
      setNotice('복사 실패: 내용을 직접 선택해 복사하세요.');
    }
  }

  return (
    <div
      className="panel monitor-session-panel"
      aria-labelledby="monitor-session-title"
    >
      <div className="monitor-session-heading">
        <div>
          <h3 id="monitor-session-title">
            <ShieldCheck size={20} />
            {String(session.seat).padStart(2, '0')}
            번 PC 연결 준비
          </h3>

          <p className="muted">{session.host}</p>
        </div>

        <button
          type="button"
          className="secondary-button"
          onClick={onClose}
          aria-label="연결 준비 패널 닫기"
        >
          <X size={18} />
        </button>
      </div>

      <div className="monitor-session-expiry">
        {expired
          ? '토큰 만료 · 새 토큰을 발급하세요.'
          : `토큰 남은 유효시간: ${minutes}:${seconds}`}
      </div>

      <div className="monitor-session-field">
        <div className="monitor-field-heading">
          <strong>1. 에이전트 실행 명령어</strong>

          <button
            type="button"
            className="secondary-button"
            disabled={expired}
            onClick={() =>
              copyText(agentCommand(session), '실행 명령어')
            }
          >
            <Copy size={14} />
            복사
          </button>
        </div>

        <textarea
          className="monitor-command"
          value={agentCommand(session)}
          readOnly
          rows={5}
          spellCheck={false}
          aria-label="에이전트 실행 명령어"
        />
      </div>

      <div className="monitor-session-field">
        <div className="monitor-field-heading">
          <strong>2. 화면 전송 인증 토큰</strong>

          <button
            type="button"
            className="secondary-button"
            disabled={expired}
            onClick={() =>
              copyText(session.token, '인증 토큰')
            }
          >
            <Copy size={14} />
            토큰 복사
          </button>
        </div>

        <input
          className="monitor-token"
          type="password"
          value={expired ? '' : session.token}
          readOnly
          autoComplete="off"
          aria-label="화면 전송 인증 토큰"
        />
      </div>

      <div className="soft-note">
        대상 PC에서 신규 에이전트 폴더를 열고 PowerShell에서 실행 명령어를 입력하세요.
        해당 폴더의 가상환경과 인증서를 사용하고, 화면 공유 동의에 y를 입력한 뒤
        인증 토큰을 붙여넣으세요.
        토큰을 다른 PC와 공유하지 마세요.
        이 패널을 닫아도 화면 전송은 종료되지 않습니다.
      </div>

      {notice && (
        <p className="monitor-copy-notice" role="status">
          {notice}
        </p>
      )}
    </div>
  );
}

export default function Monitoring({
  devices,
  lab,
  onManage,
}) {
  const [snapshot, setSnapshot] = useState(null);
  const [selected, setSelected] = useState(null);
  const [error, setError] = useState('');
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');
  const [session, setSession] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!lab) return;

    let stopped = false;
    let timer;

    async function poll() {
      try {
        const result = await api(
          `/monitoring/status?lab_id=${encodeURIComponent(lab)}`
        );

        if (!stopped) {
          setSnapshot(result);
          setError('');
        }
      } catch (err) {
        if (!stopped) {
          setSnapshot(null);
          setError(err.message);
        }
      } finally {
        if (!stopped) {
          timer = setTimeout(poll, 2000);
        }
      }
    }

    poll();

    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [lab]);

  useEffect(() => {
    if (!session) return;

    const timer = setTimeout(() => {
      setSession(current =>
        current === session ? null : current
      );
    }, Math.max(0, session.expiresAt - Date.now()));

    return () => clearTimeout(timer);
  }, [session]);

  const enabled = snapshot?.enabled === true;

  const records = new Map(
    (enabled ? snapshot.devices || [] : [])
      .map(item => [item.device_id, item])
  );

  function getInfo(device) {
    const info = records.get(device.id);

    if (
      !info ||
      info.device_uuid !== device.device_uuid ||
      device.approved_test_vm !== true
    ) {
      return null;
    }

    return info;
  }

  const connected = devices.filter(
    device => getInfo(device)?.status === 'connected'
  ).length;

  const unauthorized = enabled
    ? devices.filter(
        device =>
          device.approved_test_vm !== true ||
          getInfo(device)?.status === 'unauthorized'
      ).length
    : 0;

  const disconnected =
    devices.length - connected - unauthorized;

  const selectedDevice = devices.find(
    device => device.id === selected
  );

  const visibleSession =
    enabled &&
    session &&
    devices.some(
      device =>
        device.id === session.device_id &&
        device.device_uuid === session.device_uuid &&
        device.revision === session.revision &&
        device.approved_test_vm === true
    )
      ? session
      : null;

  async function startMonitoring(device) {
    if (
      busy ||
      !enabled ||
      device.approved_test_vm !== true
    ) return;

    const approved = window.confirm(
      `${device.seat}번 PC의 화면 모니터링을 준비합니다.\n\n` +
      '승인된 테스트 PC이며 화면 공유에 대한 동의를 ' +
      '확인했습니까?\n\n' +
      '기존 토큰이 있다면 새 토큰으로 교체됩니다.'
    );

    if (!approved) return;

    setBusy(true);
    setActionError('');
    setNotice('');
    setSession(null);

    try {
      const result = await api(
        `/monitoring/start/${encodeURIComponent(device.id)}`,
        { approved: true }
      );

      setSession({
        ...result,
        seat: device.seat,
        host: device.host,
        expiresAt: Date.now() + result.expires_in * 1000,
      });

      setNotice(
        `${device.seat}번 PC 연결 토큰이 발급되었습니다.`
      );
    } catch (err) {
      setActionError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function stopMonitoring(device) {
    if (busy) return;

    if (!window.confirm(
      `${device.seat}번 PC의 모니터링을 종료할까요?`
    )) return;

    setBusy(true);
    setActionError('');
    setNotice('');

    try {
      await api(
        `/monitoring/stop/${encodeURIComponent(device.id)}`,
        {}
      );

      setSession(current =>
        current?.device_id === device.id
          ? null
          : current
      );

      setNotice(
        `${device.seat}번 PC 모니터링을 종료했습니다.`
      );
    } catch (err) {
      setActionError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function stopAllMonitoring() {
    if (busy) return;

    if (!window.confirm(
      '모든 실습실의 모니터링 세션을 종료할까요?\n' +
      '발급된 모든 모니터링 토큰이 폐기됩니다.'
    )) return;

    setBusy(true);
    setActionError('');
    setNotice('');

    try {
      await api('/monitoring/stop-all', {});

      setSession(null);
      setNotice('전체 모니터링을 종료했습니다.');
    } catch (err) {
      setActionError(err.message);
    } finally {
      setBusy(false);
    }
  }

  function renderScreen(device, expanded) {
    return (
      <Screen
        key={`${device.id}:${device.revision}`}
        device={device}
        info={getInfo(device)}
        expanded={expanded}
        enabled={enabled}
        busy={busy}
        onExpand={() =>
          setSelected(expanded ? null : device.id)
        }
        onStart={startMonitoring}
        onStop={stopMonitoring}
      />
    );
  }

  return (
    <section aria-labelledby="monitoring-title">
      <div className="panel monitoring-summary">
        <div>
          <h2 id="monitoring-title">실습실 화면</h2>

          <p className="muted">
            {enabled
              ? '승인된 테스트 PC의 화면을 확인합니다.'
              : '모니터링 수신 기능이 비활성화되어 있습니다. 설치용 PC 연결 상태는 PC 연결 관리에서 확인하세요.'}
          </p>
        </div>

        <div className="monitor-summary-actions">
          <button
            type="button"
            className="secondary-button monitor-stop-button"
            disabled={!enabled || busy}
            onClick={stopAllMonitoring}
          >
            <Square size={15} />
            전체 모니터링 종료
          </button>

          <button
            type="button"
            className="secondary-button"
            onClick={onManage}
          >
            PC 연결 관리
          </button>
        </div>
      </div>

      <div className="monitor-stat-grid">
        <div className="panel monitor-stat">
          <span>전체 PC</span>
          <strong>{devices.length}</strong>
        </div>

        <div className="panel monitor-stat connected">
          <span>수신 중</span>
          <strong>{connected}</strong>
        </div>

        <div className="panel monitor-stat disconnected">
          <span>미연결 / 오류</span>
          <strong>{disconnected}</strong>
        </div>

        <div className="panel monitor-stat unauthorized">
          <span>권한 없음</span>
          <strong>{unauthorized}</strong>
        </div>
      </div>

      {error && (
        <div className="error-box" role="alert">
          모니터링 상태 조회 실패: {error}
        </div>
      )}

      {actionError && (
        <div className="error-box" role="alert">
          모니터링 작업 실패: {actionError}
        </div>
      )}

      {notice && (
        <div className="monitor-notice" role="status">
          {notice}
        </div>
      )}

      {visibleSession && (
        <SessionPanel
          key={`${visibleSession.device_id}:${visibleSession.expiresAt}`}
          session={visibleSession}
          onClose={() => setSession(null)}
        />
      )}

      <div className="monitor-toolbar">
        <span className="muted">
          {enabled
            ? '2초마다 화면 갱신 · 화면 조회 전용'
            : '화면 수집 비활성화'}
        </span>

        {selectedDevice && (
          <button
            type="button"
            className="secondary-button"
            onClick={() => setSelected(null)}
          >
            <Minimize2 size={16} />
            전체 화면 보기
          </button>
        )}
      </div>

      {!devices.length ? (
        <div className="panel empty-state">
          <Monitor size={32} />
          <p>실습실을 선택하고 PC를 등록하세요.</p>
        </div>
      ) : selectedDevice ? (
        <div className="monitor-expanded">
          {renderScreen(selectedDevice, true)}
        </div>
      ) : (
        <div className="monitoring-grid">
          {devices.map(device =>
            renderScreen(device, false)
          )}
        </div>
      )}

      <div className="soft-note">
        화면 모니터링은 승인된 테스트 PC에서만 사용합니다.
        화면 녹화, 원격 제어 및 키보드 입력 수집은
        지원하지 않습니다.
      </div>
    </section>
  );
}
