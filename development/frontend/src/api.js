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
export async function downloadKit(body) {
  await api('/auth/status');
  const response = await fetch('/api/setup/kit', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-InstallONE-Token': token }, body: JSON.stringify(body) });
  checkSession(response, '/setup/kit');
  if (!response.ok) throw new Error((await response.json()).detail || '다운로드 실패');
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement('a'); link.href = url; link.download = 'InstallONE-PC-setup.zip'; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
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
  if (!response.ok) throw new Error(data.detail || '요청 처리 실패');
  if (data.token) token = data.token;
  return data;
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
