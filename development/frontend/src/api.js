let token = '';
function checkSession(response, path) {
  if (response.status === 401 && path !== '/auth/login') {
    token = '';
    window.dispatchEvent(new Event('installone-auth-required'));
  }
}
export function parseDeviceCsv(text) {
  const lines = text.replace(/^\uFEFF/,'').trim().split(/\r?\n/).filter(line => line.trim());
  if (!lines.length || lines.length > 200) throw new Error('CSV는 1~200행이어야 합니다.');
  return lines.map(line => {
    const cells = line.split(',').map(value => value.trim());
    if (cells.length !== 6 || !['true','false'].includes(cells[5])) throw new Error('CSV는 좌석,UUID,IPv4,포트,연결별칭,true/false 형식입니다.');
    return { seat: Number(cells[0]), device_uuid: cells[1], host: cells[2], port: Number(cells[3]), credential_id: cells[4], approved_test_vm: cells[5] === 'true' };
  });
}
export function parseDeviceFiles(texts) {
  const records = texts.map(text => JSON.parse(text.replace(/^\uFEFF/, ''))).flat();
  if (!records.length || records.length > 200) throw new Error('PC 파일은 총 1~200대여야 합니다.');
  if (records.some(record => !record || typeof record !== 'object' || Array.isArray(record)
    || !Number.isInteger(record.seat) || record.seat < 1 || record.seat > 10000
    || typeof record.host !== 'string' || !record.host.trim() || record.host.length > 15)) {
    throw new Error('PC 파일의 좌석 번호와 IPv4 주소 형식을 확인하세요.');
  }
  return records;
}
export async function api(path, body, extraHeaders = {}, retry = true) {
  const response = await fetch(`/api${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? {} : { 'Content-Type': 'application/json', 'X-InstallONE-Token': token, ...extraHeaders },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json();
  checkSession(response, path);
  // This code is returned only before dispatch; never replay a failed installation or a lost response.
  if (retry && response.status === 403 && data.code === 'csrf_expired' && body !== undefined) {
    await api('/auth/status');
    return api(path, body, extraHeaders, false);
  }
  if (!response.ok) {
    const error = new Error(data.detail || '요청 처리 실패');
    error.status = response.status;
    throw error;
  }
  if (data.token && !path.startsWith('/monitoring/')) token = data.token;
  return data;
}
export async function restoreConversation() {
  const id = localStorage.getItem('installone-conversation');
  if (!id) return null;
  try {
    return await api('/conversations/' + encodeURIComponent(id));
  } catch (error) {
    if (error.status !== 404) throw error;
    // Switching modes or record files can leave a pointer to a different database.
    if (localStorage.getItem('installone-conversation') === id) localStorage.removeItem('installone-conversation');
    return null;
  }
}
const labels = {
  ready: '연결 확인', mock_ready: '체험 PC', queued: '대기', running: '진행 중', checking: '상태 확인 중',
  installed: '신규 설치', reused: '기존 설치 재사용', mock_installed: '모의 신규 설치', mock_reused: '모의 재사용',
  connection_failed: '연결 실패', install_failed: '설치 실패', verification_failed: '검증 실패',
  needs_review: '확인 필요', verified_after_review: '재조회 검증 완료', not_installed: '설치 없음 확인',
  finished: '작업 종료', clarify: '조금만 더 알려 주세요', unsupported: '프로그램 확인 필요', ai_error: 'AI 연결/응답 오류',
  authentication_failed: '인증 실패', host_key_failed: '호스트 키 확인 필요', identity_mismatch: '장치 불일치',
  permission_failed: '권한 부족', configuration_error: '연결 준비 필요', unknown: '점검 전', busy: '진행 여부 확인 필요', package_manager_missing: '설치 기능 준비 필요',
};
export const label = value => labels[value] || value;
export function resultSummary(result, stage) {
  if (result.status === 'running') return {
    connection: 'PC에 연결하고 있어요.', preflight: '설치된 프로그램을 확인하고 있어요.',
    install: '프로그램을 설치하고 있어요.', verification: '설치가 잘됐는지 확인하고 있어요.',
    reconcile: '설치 상태를 다시 확인하고 있어요.',
  }[stage] || '작업을 진행하고 있어요.';
  if (result.status === 'verification_failed' && result.detail?.reason === 'launch_failed') return '프로그램을 설치했지만 실행 준비를 마치지 못했어요.';
  return {
    queued: '차례를 기다리고 있어요.', checking: '설치 상태를 다시 확인하고 있어요.',
    installed: '설치가 완료됐어요.', reused: '이미 설치된 프로그램을 사용할 수 있어요.',
    verified_after_review: '설치된 프로그램을 확인했어요.',
    mock_installed: '새로 설치된 경우의 체험 결과입니다.', mock_reused: '이미 설치된 경우의 체험 결과입니다.',
    connection_failed: '설치 전 연결·준비 점검을 마치지 못했어요. 설치 명령은 보내지 않았습니다.',
    install_failed: '설치를 마치지 못했어요.', verification_failed: '설치 결과를 확인하지 못했어요.',
    needs_review: '설치 완료 여부를 아직 확정하지 못했어요.', not_installed: '설치된 프로그램을 찾지 못했어요.',
  }[result.status] || '현재 상태를 확인해 주세요.';
}
export function registeredTargets(catalog, lab, records) {
  const uuids = new Set(records.filter(r => !r.revoked_key).map(r => r.device_uuid.toLowerCase()));
  return catalog.devices.filter(d => d.lab_id === lab && uuids.has(d.device_uuid.toLowerCase()));
}
export async function checkConnections(devices, progress, request = api) {
  let next = 0, done = 0, ready = 0;
  const failed = [];
  progress({ done, total: devices.length, ready });
  await Promise.all(Array.from({ length: Math.min(4, devices.length) }, async () => {
    while (next < devices.length) {
      const device = devices[next++];
      try {
        const result = await request(`/devices/${device.id}/readiness`, {});
        if (['ready', 'mock_ready'].includes(result.status)) ready++;
        else failed.push(device.seat);
      } catch { failed.push(device.seat); }
      progress({ done: ++done, total: devices.length, ready });
    }
  }));
  return { total: devices.length, ready, failed };
}
export function historyOutcome(job) {
  const success = job.mode === 'mock' ? job.summary.mock_success : job.summary.real_success;
  const review = job.summary.needs_review;
  const failed = Math.max(0, job.summary.completed - success - review);
  const group = job.state === 'running' ? 'running' : review || failed ? 'attention' : 'done';
  const title = group === 'running' ? '진행 중' : review ? '확인 필요' : failed ? (success ? '일부 실패' : '실패') : '완료';
  return { group, title, success, review, failed };
}
export const scopeName = value => value === 'machine' ? '모든 사용자 (학생 계정 별도 검증)' : '원격 관리 계정 전용';
export const date = value => value ? new Date(value).toLocaleString('ko-KR', { timeZone: 'Asia/Seoul' }) : '점검 전';
