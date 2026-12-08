"""Trust-boundary contracts; no client or AI field can contain executable code."""
import ipaddress
import re
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

# Development fixtures only; never registered automatically in SSH mode.
MOCK_PACKAGES = [('Git', 'Git.Git', '2.49.0'), ('Visual Studio Code', 'Microsoft.VisualStudioCode', '1.99.3'),
                 ('7-Zip', '7zip.7zip', '24.09'), ('VLC media player', 'VideoLAN.VLC', '3.0.21')]
AI_TEXT_LIMIT = 6000

# SHA256-verified official MSI properties; see OPERATIONS.md. Never infer numeric equivalence.
# shortcut: only reviewed releases are mapped; add evidence before supporting another mismatch.
WINGET_MSI_RELEASES = {
    'EclipseAdoptium.Temurin.21.JDK@21.0.13.102': {
        'version': '21.0.13.10002', 'product_code': '{EDA66F05-1E77-48BF-96D1-D74358434223}', 'scope': 'machine',
    },
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Device(StrictModel):
    seat: int = Field(ge=1, le=10000)
    device_uuid: str
    host: str
    port: int = Field(default=22, ge=1, le=65535)
    credential_id: str = Field(default='lab', pattern=r'^[A-Za-z0-9_-]{1,40}$')
    approved_test_vm: bool = False

    @field_validator('device_uuid')
    @classmethod
    def uuid_value(cls, value):
        parsed = UUID(value)
        if parsed.int in (0, 2**128 - 1):
            raise ValueError('장치 UUID를 확인하세요.')
        return str(parsed)

    @field_validator('host')
    @classmethod
    def host_value(cls, value):
        address = ipaddress.IPv4Address(value)
        if not address.is_private or address.is_loopback or address.is_unspecified or address.is_multicast or address.is_link_local:
            raise ValueError('사설망 대상 VM IPv4 주소만 허용합니다.')
        return str(address)


class LabLayout(StrictModel):
    """Seat map of one lab: a cols x rows grid; cells maps a seat number to a cell index (row * cols + col).
    Empty cells are aisles. Only positions are stored; device records are not touched."""
    cols: int = Field(ge=1, le=30)
    rows: int = Field(ge=1, le=40)
    cells: dict[str, int] = Field(max_length=1200)

    @model_validator(mode='after')
    def cells_fit(self):
        size, used = self.cols * self.rows, set()
        for seat, cell in self.cells.items():
            if not re.fullmatch(r'[1-9][0-9]{0,4}', seat) or int(seat) > 10000:
                raise ValueError('좌석 번호를 확인하세요.')
            if not 0 <= cell < size:
                raise ValueError('배치 칸이 강의실 크기를 벗어났습니다.')
            if cell in used:
                raise ValueError('한 칸에는 PC를 한 대만 놓을 수 있습니다.')
            used.add(cell)
        return self


class ProfileEdit(StrictModel):
    version: str = Field(pattern=r'^3\.[1-9][0-9]?\.[0-9]{1,2}$')
    scope: Literal['remote_user', 'machine']


def profile_data(edit=None):
    edit = edit or ProfileEdit(version='3.14.7', scope='machine')
    compact = ''.join(edit.version.split('.')[:2])
    root = '%LOCALAPPDATA%' if edit.scope == 'remote_user' else '%ProgramFiles%'
    return dict(id='python-lab', name='Python 실습환경', **edit.model_dump(),
                source=f'https://www.python.org/ftp/python/{edit.version}/python-{edit.version}-amd64.exe',
                signature='Valid / Python Software Foundation',
                target=f'InstallONE\\Python{compact}', executable=f'{root}\\InstallONE\\Python{compact}\\python.exe',
                reuse='전용 경로의 정확한 버전 + 예제 42 + pip, 진행 중 표시 없음',
                version_check='platform.python_version()', example='print(sum([20,22]))', expected='42',
                additional_checks=['python -I -m pip --version', '장치 UUID', '학생 계정 별도 확인'],
                path_changed=True, student_verified=False)


def launch_info(profile):
    """Fixed launch guidance only; never send machine-specific paths to the AI."""
    if profile.get('id') == 'python-lab' and re.fullmatch(r'3\.[1-9][0-9]?\.[0-9]{1,2}', str(profile.get('version', ''))):
        version = profile['version']
        root = '%ProgramFiles%' if profile.get('scope') == 'machine' else '%LOCALAPPDATA%'
        return dict(menu=[f'Python {version} (InstallONE)', f'IDLE {version} (InstallONE)'],
                    folder=root + '\\InstallONE\\Python' + ''.join(version.split('.')[:2]),
                    executable='python.exe', command='python')
    program = {'Git.Git': ('Git Bash', 'git'), 'Microsoft.VisualStudioCode': ('Visual Studio Code', 'code'),
               'EclipseFoundation.Eclipse.Java': ('Eclipse IDE', 'eclipse'),
               'ArduinoSA.IDE.stable': ('Arduino IDE', '"Arduino IDE.exe"')}.get(profile.get('package_id'))
    return dict(menu=[program[0] + ' (InstallONE)'], command=program[1]) if program else None


class ProgramInput(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    package_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._+-]{1,100}$')
    version: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$')
    scope: Literal['remote_user', 'machine']
    aliases: list[str] = Field(default_factory=list, max_length=10)

    @field_validator('name', 'version')
    @classmethod
    def nonempty(cls, value, info):
        if not value.strip() or (info.field_name == 'version' and value.lower() in ('latest', 'unknown')):
            raise ValueError('프로그램 이름과 정확한 버전을 입력하세요.')
        return value.strip()

    @field_validator('aliases')
    @classmethod
    def valid_aliases(cls, values):
        if any(not v.strip() or len(v) > 60 for v in values):
            raise ValueError('검색 이름은 1~60자입니다.')
        return [v.strip() for v in values]


def winget_profile(body, mode):
    return dict(**body.model_dump(), id='winget:' + body.package_id, engine='winget',
                catalog_mode=mode, source='winget', executable='프로그램 기본 설치 경로',
                reuse='패키지 ID·정확한 버전의 설치 목록 확인 (실행 기능·학생 계정 별도 확인)',
                verification='package_inventory', student_verified=False)


def default_programs(mode='ssh'):
    # Fixed, reviewed WinGet releases; startup never searches or installs on a PC.
    items = [
        ('Git', 'Git.Git', '2.56.1', ['깃', 'git']),
        ('Visual Studio Code', 'Microsoft.VisualStudioCode', '1.148.0', ['VS Code', 'VSCode', '브이에스코드', '비주얼 스튜디오 코드']),
        ('Eclipse (JDK 21)', 'EclipseFoundation.Eclipse.Java', '2026-09', ['이클립스', 'Eclipse', 'Eclipse JDK 21']),
        ('Arduino IDE', 'ArduinoSA.IDE.stable', '2.3.11', ['아두이노', 'Arduino']),
    ]
    profiles = [dict(winget_profile(ProgramInput(name=n, package_id=p, version=v, scope='machine', aliases=a), mode),
                     builtin=True) for n, p, v, a in items]
    eclipse = profiles[2]
    eclipse['dependencies'] = [winget_profile(ProgramInput(name='Eclipse Temurin JDK 21',
        package_id='EclipseAdoptium.Temurin.21.JDK', version='21.0.13.102', scope='machine'), mode)]
    eclipse['reuse'] = 'JDK 21과 Eclipse 각각의 패키지 ID·고정 버전·설치 범위 확인. IDE 실행·프로젝트 JDK 선택은 별도 확인.'
    return profiles


def program_group_id(profile):
    # Only known CPython package identities are merged; names alone are not reliable.
    if profile['id'] == 'python-lab' or re.fullmatch(r'Python\.Python\.3\.\d+', profile.get('package_id', ''), re.I):
        return 'python'
    return profile['id']


class ProgramVersionChoice(StrictModel):
    group_id: str = Field(min_length=1, max_length=120)
    profile_id: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=64)


class PackageSearch(StrictModel):
    device_id: str
    query: str = Field(min_length=2, max_length=101)
    exact: bool = False


class ProgramRequest(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    note: str = Field(default='', max_length=1000)


class AIResult(StrictModel):
    # Provider metadata is not part of the model's generated JSON contract.
    _ai_call: dict | None = PrivateAttr(default=None)
    status: Literal['ready', 'clarify', 'unsupported', 'answer']
    seats: list[int] = Field(max_length=200)
    all_seats: bool
    profile: str = Field(max_length=120)
    version: str = Field(max_length=64)
    scope: str = Field(max_length=30)
    question: str = Field(max_length=AI_TEXT_LIMIT,
                          description='사용자에게 표시할 답변. status가 answer이면 반드시 실제 답변 내용을 채운다.')
    unsupported: list[str] = Field(max_length=20)

    @field_validator('question')
    @classmethod
    def answer_has_content(cls, value, info):
        if info.data.get('status') == 'answer' and not value.strip():
            raise ValueError('답변 내용이 비어 있습니다.')
        return value


class Turn(StrictModel):
    text: str = Field(min_length=1, max_length=1000)
    lab_id: str | None = None
    conversation_id: str | None = None
    job_id: str | None = Field(default=None, max_length=64)
    version: int = Field(default=0, ge=0)


class PlanRef(StrictModel):
    plan_id: str
    version: int = Field(ge=1)
