"""One visible control window owns one localhost server; closing it stops that server."""
import json
import os
from pathlib import Path
import queue
import shutil
import socket
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser
import zipfile
from dotenv import set_key

from installone.maintenance import RecoveryRequired, backup_records, restore_records
from installone.desktop_keys import AccessKeyWindow
from installone.security import OperatorAuth, operator_path, private_directory, protect
from installone.settings import ASSETS, ROOT, Settings
from server import build_server
from installone.monitor_network import monitor_addresses
from installone.monitor_preferences import (
    load_saved_addresses,
    add_address,
    remove_address,
)
from installone.monitor_deploy import (
    ensure_monitor_certificate,
    build_monitor_agent_kit,
)

CONFIG = ROOT / 'runtime/launcher.json'
KEY_GUIDE = 'https://docs.mindlogic.ai/docs/hallym-ac/api-gateway/getting-started/authentication'
KEY_HELP = 'HAI-GPT 로그인 → 왼쪽 아래 API Gateway → API 키 생성\n발급된 키를 복사해 위 입력란에 붙여 넣으세요. 체험 모드는 키 없이 사용할 수 있습니다.'
MOCK_KEY_HELP = '체험 모드는 모의 실행입니다. 키와 모델에 아무 값이나 입력하거나 비워 두어도 됩니다.\n체험에서 입력한 값은 저장하거나 실제 AI 호출에 사용하지 않습니다.'


class AISetupRequired(ValueError):
    pass


def prepare_startup(real):
    required = ['frontend/dist/index.html', 'scripts/prepare_pc.ps1', 'scripts/python_task.ps1', 'scripts/winget_task.ps1', 'scripts/launch_tools.ps1']
    if getattr(sys, 'frozen', False):
        required.append('pc-setup.zip')
    if any(not (ASSETS / name).is_file() for name in required):
        raise ValueError('프로그램 파일이 없습니다. 배포 ZIP 전체를 새 폴더에 풀어 주세요. 소스 개발자는 프론트와 EXE를 빌드하세요.')
    private_directory(ROOT / 'runtime')
    if real:
        if not shutil.which('ssh') or not shutil.which('ssh-keygen'):
            raise ValueError('Windows 설정 → 선택적 기능에서 OpenSSH 클라이언트를 설치한 뒤 다시 시작하세요. 체험 모드는 설치 없이 사용할 수 있습니다.')
        settings = Settings()
        if settings.env_path.exists():
            protect(settings.env_path)
        values = settings.secrets()
        if not (values.get('HAIGPT_API_KEY') or '').strip() or not (values.get('HAIGPT_MODEL') or '').strip():
            raise AISetupRequired('실제 운영에 사용할 HAI-GPT API 키와 모델을 설정하세요.')


def save_ai_settings(key, model):
    if not key.strip() or not model.strip() or any(c in key + model for c in '\r\n\x00'):
        raise ValueError('HAI-GPT API 키와 모델을 한 줄로 입력하세요.')
    path = Settings().env_path
    if not path.parent.exists():
        private_directory(path.parent)
    if not path.exists():
        path.touch()
    protect(path)
    set_key(str(path), 'HAIGPT_API_KEY', key.strip())
    set_key(str(path), 'HAIGPT_MODEL', model.strip())
    protect(path)


def load_config():
    if not CONFIG.exists():
        return {'mode': 'mock', 'db': 'runtime/mock.sqlite3'}
    protect(CONFIG)
    value = json.loads(CONFIG.read_text(encoding='utf-8'))
    if not isinstance(value, dict) or value.get('mode') not in ('mock', 'ssh') or not isinstance(value.get('db'), str) or type(value.get('real_setup_complete', False)) is not bool:
        raise ValueError('runtime/launcher.json의 실행 설정을 확인해 주세요. mode는 mock 또는 ssh여야 합니다.')
    if not (ROOT / value['db']).resolve().is_relative_to((ROOT / 'runtime').resolve()):
        raise ValueError('기록 위치는 runtime 폴더 안이어야 합니다.')
    return value


class Desktop:
    def __init__(self, root):
        self.root, self.server, self.thread = root, None, None
        root.iconbitmap(default=str(ASSETS / 'assets/installone.ico'))
        self.messages = queue.Queue()
        self.url, self.opened, self.closing = '', False, False
        config = load_config()
        self.real_setup_complete = config.get('real_setup_complete', False)
        self.monitor_enabled = tk.BooleanVar(value=False)
        addresses = self.available_monitor_addresses()
        saved_host = config.get('monitor_host', '')
        self.monitor_host = tk.StringVar(
            value=saved_host if saved_host in addresses
            else addresses[0] if len(addresses) == 1
            else ''
        )
        self.mode, self.db = tk.StringVar(value='실제 운영' if config['mode'] == 'ssh' else '체험'), tk.StringVar(value=config['db'])
        self.status = tk.StringVar(value='사용 모드를 확인하고 서버 시작을 누르세요. 준비가 끝나면 관리 화면이 열립니다.')
        root.title('InstallONE')
        root.geometry('780x740')
        root.minsize(760, 700)
        style = ttk.Style(root)
        style.configure('.', font=('맑은 고딕', 10))
        frame = ttk.Frame(root, padding=24)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='InstallONE', font=('맑은 고딕', 22, 'bold')).pack(anchor='w')
        ttk.Label(frame, textvariable=self.status, wraplength=590).pack(anchor='w', pady=(12, 18))
        row = ttk.Frame(frame)
        row.pack(fill='x')
        ttk.Label(row, text='사용 모드').pack(side='left', padx=(0, 12))
        self.modes = ttk.Combobox(row, textvariable=self.mode, values=['체험', '실제 운영'], state='readonly', width=15)
        self.modes.pack(side='left')

        monitor_frame = ttk.LabelFrame(
            frame,
            text='VM 화면 모니터링',
            padding=10,
        )
        monitor_frame.pack(fill='x', pady=(14, 0))

        self.monitor_check = ttk.Checkbutton(
            monitor_frame,
            text='승인된 VM 화면 모니터링 활성화',
            variable=self.monitor_enabled,
        )
        self.monitor_check.pack(anchor='w')

        address_row = ttk.Frame(monitor_frame)
        address_row.pack(fill='x', pady=6)

        ttk.Label(
            address_row,
            text='관리 PC IP 주소',
        ).pack(side='left', padx=(0, 10))

        self.monitor_addresses = ttk.Combobox(
            address_row,
            textvariable=self.monitor_host,
            values=addresses,
            state='readonly',
            width=20,
        )
        self.monitor_addresses.pack(side='left')

        self.monitor_refresh = ttk.Button(
            address_row,
            text='새로고침',
            command=self.refresh_monitor_addresses,
        )
        self.monitor_refresh.pack(side='left', padx=8)

        manual_row = ttk.Frame(monitor_frame)
        manual_row.pack(fill='x', pady=4)

        self.manual_monitor_host = tk.StringVar()

        self.monitor_entry = ttk.Entry(
            manual_row,
            textvariable=self.manual_monitor_host,
            width=25,
        )
        self.monitor_entry.pack(side='left', padx=(0, 8))

        self.monitor_add = ttk.Button(
            manual_row,
            text='\ucd94\uac00',
            command=self.add_monitor_address,
        )
        self.monitor_add.pack(side='left', padx=4)

        self.monitor_remove = ttk.Button(
            manual_row,
            text='\uc0ad\uc81c',
            command=self.remove_monitor_address,
        )
        self.monitor_remove.pack(side='left', padx=4)

        ttk.Label(
            monitor_frame,
            text='대상 VM과 통신 가능한 주소를 선택하세요. HTTPS 포트: 8766',
            wraplength=650,
        ).pack(anchor='w', pady=4)

        self.monitor_export = ttk.Button(
            monitor_frame,
            text='모니터링 에이전트 ZIP 저장',
            command=self.export_monitor_agent,
        )
        self.monitor_export.pack(anchor='w')
        self.modes.bind('<<ComboboxSelected>>', lambda _: self.db.set('runtime/ssh.sqlite3' if self.mode.get() == '실제 운영' else 'runtime/mock.sqlite3'))
        ttk.Label(frame, text='사용할 기록 파일 (실습실·PC·작업·채팅)', font=('맑은 고딕', 10, 'bold')).pack(anchor='w', pady=(18, 5))
        ttk.Label(frame, textvariable=self.db, wraplength=590).pack(anchor='w')
        self.choose = ttk.Button(frame, text='기존 기록 선택', command=self.choose_db)
        self.choose.pack(anchor='w', pady=8)
        buttons = ttk.Frame(frame)
        buttons.pack(fill='x', pady=12)
        self.start_button = ttk.Button(buttons, text='서버 시작', command=self.start)
        self.start_button.pack(side='left', padx=(0, 10))
        ttk.Button(buttons, text='관리 화면 열기', command=self.open_browser).pack(side='left', padx=(0, 10))
        self.stop_button = ttk.Button(buttons, text='서버 종료', command=self.stop, state='disabled')
        self.stop_button.pack(side='left')
        tools = ttk.Frame(frame)
        tools.pack(fill='x', pady=8)
        self.offline_buttons = []
        for title, action in [('기록 백업', self.backup), ('기록 복원', self.restore), ('비밀번호 재설정', self.reset_password), ('AI 설정', self.ai_settings)]:
            button = ttk.Button(tools, text=title, command=action)
            button.pack(side='left', padx=(0, 10))
            self.offline_buttons.append(button)
        self.access_button = ttk.Button(tools, text='연결 준비·접근키', command=self.access_keys)
        self.access_button.pack(side='left')
        ttk.Label(frame, text='처음 실제 운영은 연결 준비 → HAI-GPT 연결 → 시작 순서로 진행해요.\n백업·복원·비밀번호·AI 설정 변경은 서버 종료 후 사용할 수 있어요.\n기록 백업에는 API 키·SSH 키·로그인 정보가 포함되지 않아요.\n이 창을 닫으면 서버도 종료돼요. 브라우저만 닫으면 서버는 계속 실행돼요.', wraplength=650).pack(anchor='w', pady=14)
        ttk.Label(frame, text=f'데이터 위치: {ROOT}', wraplength=650).pack(anchor='w')
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(200, self.poll)
        root.after_idle(self.launch)

    def launch(self):
        if not CONFIG.exists() or (self.mode.get() == '실제 운영' and not self.real_setup_complete):
            self.initial_setup()

    def initial_setup(self):
        dialog = tk.Toplevel(self.root)
        dialog.title('InstallONE 처음 시작하기')
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=24)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='처음 한 번만 준비하면 됩니다', font=('맑은 고딕', 16, 'bold')).pack(anchor='w')
        ttk.Label(frame, text='실제 운영: 연결 준비 → HAI-GPT 연결 → 시작\n체험: 모의 PC와 모의 AI로 바로 시작\n처음 열린 관리 화면에서 담당자 비밀번호를 설정하세요.', wraplength=480).pack(anchor='w', pady=14)
        mode = tk.StringVar(value=self.mode.get())
        for title in ('체험', '실제 운영'):
            ttk.Radiobutton(frame, text=title, variable=mode, value=title,
                            command=lambda: show_mode()).pack(anchor='w')
        ttk.Label(frame, text='체험은 모의로 동작합니다. 실제 운영에는 OpenSSH 클라이언트와\nHAI-GPT 연결 설정이 필요합니다.', wraplength=480).pack(anchor='w', pady=12)
        mock_fields = ttk.Frame(frame)
        key = tk.StringVar()
        model = tk.StringVar(value='gpt-6-luna')
        for title, variable, hidden in [('HAI-GPT API 키', key, '●'), ('모델', model, '')]:
            ttk.Label(mock_fields, text=title).pack(anchor='w')
            ttk.Entry(mock_fields, textvariable=variable, show=hidden, width=48).pack(fill='x', pady=4)
        ttk.Label(mock_fields, text=MOCK_KEY_HELP, wraplength=480).pack(anchor='w', pady=(8, 4))
        error = tk.StringVar()
        error_label = ttk.Label(frame, textvariable=error, wraplength=480, foreground='#b42318')
        error_label.pack(anchor='w', pady=12)
        next_label = tk.StringVar()
        def show_mode():
            next_label.set('연결 준비' if mode.get() == '실제 운영' else '준비하고 시작')
            if mode.get() == '실제 운영':
                mock_fields.pack_forget()
            else:
                mock_fields.pack(fill='x', before=error_label)
        show_mode()
        def begin():
            try:
                prepare_startup(False)
            except (OSError, ValueError) as exc:
                error.set(str(exc))
                return
            self.mode.set(mode.get())
            self.db.set('runtime/ssh.sqlite3' if mode.get() == '실제 운영' else 'runtime/mock.sqlite3')
            dialog.destroy()
            self.start()
        ttk.Button(frame, textvariable=next_label, command=begin).pack(anchor='e')
        self.status.set('최초 설정을 마치면 관리 화면이 열립니다.')

    def path(self):
        path = (ROOT / self.db.get()).resolve()
        if not path.is_relative_to((ROOT / 'runtime').resolve()):
            raise ValueError('기록 파일은 runtime 폴더 안에서 선택하세요.')
        return path

    def choose_db(self):
        path = filedialog.askopenfilename(parent=self.root, title='사용할 기존 작업 기록', initialdir=ROOT / 'runtime', filetypes=[('작업 기록', '*.sqlite3')])
        if path:
            candidate = Path(path).resolve()
            if candidate.is_relative_to((ROOT / 'runtime').resolve()) and candidate.parent.name != 'backups' and candidate.name not in ('operator-sessions.sqlite3', 'ai-usage.sqlite3'):
                self.db.set(str(candidate.relative_to(ROOT)))
            else:
                messagebox.showerror('기록 선택', 'runtime 안의 작업 기록 파일을 선택하세요. 백업은 기록 복원 버튼을 사용하세요.', parent=self.root)

    def available_monitor_addresses(self):
        return sorted(
            set(monitor_addresses())
            | set(load_saved_addresses())
        )

    def add_monitor_address(self):
        try:
            host = add_address(
                self.manual_monitor_host.get()
            )
            self.refresh_monitor_addresses()
            self.monitor_host.set(host)
            self.manual_monitor_host.set('')
        except Exception as exc:
            messagebox.showerror('IP', str(exc))

    def remove_monitor_address(self):
        try:
            host = self.monitor_host.get()

            if not host:
                return

            remove_address(host)
            self.refresh_monitor_addresses()

        except Exception as exc:
            messagebox.showerror('IP', str(exc))

    def refresh_monitor_addresses(self):
        addresses = self.available_monitor_addresses()
        self.monitor_addresses.configure(values=addresses)

        if self.monitor_host.get() not in addresses:
            self.monitor_host.set(
                addresses[0] if len(addresses) == 1 else ''
            )

    def selected_monitor_host(self):
        host = self.monitor_host.get()

        if not host or host not in monitor_addresses():
            raise ValueError(
                '대상 VM과 통신 가능한 관리 PC IP 주소를 선택하세요.'
            )

        return host

    def controls(self, running):
        state = 'disabled' if running else 'normal'

        self.monitor_entry.configure(state=state)
        self.monitor_add.configure(state=state)
        self.monitor_remove.configure(state=state)
        self.monitor_addresses.configure(
            state='disabled' if running else 'readonly'
        )
        self.monitor_refresh.configure(
            state='disabled' if running else 'normal'
        )
        self.modes.configure(state='disabled' if running else 'readonly')
        self.monitor_check.configure(
            state='disabled' if running else 'normal'
        )
        self.monitor_export.configure(
            state='disabled' if running else 'normal'
        )
        self.choose.configure(state='disabled' if running else 'normal')
        self.start_button.configure(state='disabled' if running else 'normal')
        self.stop_button.configure(state='normal' if running else 'disabled')
        for button in self.offline_buttons:
            button.configure(state='disabled' if running else 'normal')

    def export_monitor_agent(self):
        if self.mode.get() != '실제 운영':
            messagebox.showinfo(
                '실제 운영 선택',
                '승인된 VM 테스트는 실제 운영 모드에서 준비하세요.',
                parent=self.root,
            )
            return

        if self.thread and self.thread.is_alive():
            return

        if not messagebox.askyesno(
            'VM 모니터링 준비',
            '승인된 테스트 VM에만 에이전트를 전달할까요?',
            parent=self.root,
        ):
            return

        destination = filedialog.asksaveasfilename(
            parent=self.root,
            title='모니터링 에이전트 ZIP 저장',
            initialfile='InstallONE-Monitor-Agent.zip',
            defaultextension='.zip',
            filetypes=[('ZIP 파일', '*.zip')],
        )

        if not destination:
            return

        try:
            data = build_monitor_agent_kit(self.selected_monitor_host())
            Path(destination).write_bytes(data)

            messagebox.showinfo(
                '에이전트 저장 완료',
                '승인된 테스트 VM에 ZIP을 전달하세요.\n'
                '개인키와 세션 토큰은 포함되지 않습니다.',
                parent=self.root,
            )
        except Exception as exc:
            messagebox.showerror(
                '에이전트 저장 실패',
                str(exc),
                parent=self.root,
            )

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        with socket.socket() as sock:
            sock.settimeout(.2)
            if sock.connect_ex(('127.0.0.1', 8765)) == 0:
                messagebox.showinfo('서버 실행 중', '8765 포트를 사용하는 서버가 이미 있어요. 먼저 그 서버를 종료해 주세요. 다른 서버를 강제로 종료하지 않습니다.', parent=self.root)
                return
        try:
            path, real = self.path(), self.mode.get() == '실제 운영'
            try:
                prepare_startup(real)
            except AISetupRequired:
                if self.real_setup_complete:
                    raise
            private_directory(path.parent)
        except AISetupRequired:
            self.status.set('HAI-GPT 설정을 저장하면 실제 운영을 시작합니다.')
            self.ai_settings(start_after_save=True)
            return
        except (OSError, ValueError) as exc:
            messagebox.showerror('실행 설정 확인', str(exc), parent=self.root)
            return
        if real and not self.real_setup_complete:
            self.status.set('1/2 · 연결 준비를 마친 뒤 HAI-GPT 연결로 넘어갑니다.')
            if self.access_keys(first_setup=True):
                self.status.set('2/2 · HAI-GPT 연결 설정을 저장하면 시작합니다.')
                self.ai_settings(start_after_save=True, first_setup=True)
            return
        monitor_host = None

        if self.monitor_enabled.get():
            if not real:
                messagebox.showinfo(
                    '실제 운영 선택',
                    '모니터링은 실제 운영 모드에서만 사용할 수 있습니다.',
                    parent=self.root,
                )
                return

            if not messagebox.askyesno(
                'VM 모니터링 활성화',
                '승인된 VMware 테스트 PC의 화면 수신을 활성화할까요?',
                parent=self.root,
            ):
                return

            try:
                monitor_host = self.selected_monitor_host()
                ensure_monitor_certificate(monitor_host)
            except Exception as exc:
                messagebox.showerror(
                    '모니터링 준비 실패',
                    str(exc),
                    parent=self.root,
                )
                return

        self.controls(True)
        self.opened, self.server = False, None
        self.status.set('설정과 기록을 확인하고 관리 화면을 준비하고 있어요.')
        def run():
            try:
                self.server, self.url = build_server(
                    path,
                    'haigpt' if real else 'mock',
                    'ssh' if real else 'mock',
                    monitor_host=monitor_host,
                )
                self.server.run()
            except (Exception, SystemExit) as exc:
                self.messages.put(str(exc) or '서버 시작에 실패했습니다. runtime/desktop.log를 확인하세요.')
        self.thread = threading.Thread(target=run)
        self.thread.start()

    def open_browser(self):
        if self.server and self.server.started and not self.server.should_exit:
            # Only the very first setup uses a one-time link. Normal access is always the plain URL.
            url = self.url if not operator_path(self.path(), 'ssh' if self.mode.get() == '실제 운영' else 'mock').exists() else 'http://127.0.0.1:8765/'
            webbrowser.open(url)
        else:
            messagebox.showinfo('서버 준비', '서버 시작을 누르고 준비가 끝날 때까지 기다려 주세요.', parent=self.root)

    def stop(self):
        if self.server:
            self.server.should_exit = True
            self.status.set('서버를 종료하고 있어요. 진행 중인 작업이 있으면 안전하게 마칠 때까지 기다립니다.')
            self.stop_button.configure(state='disabled')
        else:
            messagebox.showinfo('서버 준비 중', '시작 준비가 끝난 뒤 종료할 수 있어요.', parent=self.root)

    def backup(self):
        try:
            path = backup_records(self.path())
            messagebox.showinfo('기록 백업 완료', f'실습실·PC 등록·채팅·작업 기록을 저장했어요.\n\n{path}\n\n이 파일에는 운영 기록이 있으니 담당자만 보관해 주세요.', parent=self.root)
        except Exception as exc:
            messagebox.showerror('백업하지 못했어요', str(exc), parent=self.root)

    def restore(self):
        chosen = filedialog.askopenfilename(parent=self.root, title='복원할 기록 백업', initialdir=self.path().parent / 'backups', filetypes=[('작업 기록 백업', '*.sqlite3')])
        if not chosen or not messagebox.askyesno('기록 복원', '남아 있는 현재 기록을 보관한 다음 선택한 시점으로 되돌립니다.\nPC에 설치된 프로그램은 되돌리지 않아요.\n복원 후에는 새 설치 계획을 만들어야 합니다. 진행할까요?', parent=self.root):
            return
        try:
            try:
                previous = restore_records(self.path(), chosen)
            except RecoveryRequired as exc:
                if not messagebox.askyesno('손상·삭제된 기록 복구', f'{exc}\n\n각 PC에서 InstallONE 설치 작업이 모두 끝났는지 먼저 확인해 주세요.\n작업이 남아 있거나 상태를 모르면 취소하세요.\n\n모든 PC의 작업 종료를 확인했고, 백업 시점으로 복구할까요?', parent=self.root):
                    return
                previous = restore_records(self.path(), chosen, recovery_confirmed=True)
            preserved = f'이전 기록을 보관한 위치:\n{previous}' if previous else '기존 기록 파일이 없어 보관할 원본은 없어요.'
            messagebox.showinfo('복원 완료', f'기록을 복원했어요.\n{preserved}\n서버를 시작하고 실습실과 PC 상태를 확인해 주세요.', parent=self.root)
        except Exception as exc:
            messagebox.showerror('복원하지 못했어요', str(exc), parent=self.root)

    def reset_password(self):
        dialog = tk.Toplevel(self.root)
        dialog.title(f'{self.mode.get()} 담당자 비밀번호 재설정')
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=24)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text=f'이 Windows 담당자 계정의 권한으로 {self.mode.get()} 비밀번호를 재설정해요.\n이 모드의 로그인만 종료하며 다른 모드의 비밀번호와 기록은 유지합니다.\n12자 이상인 새 비밀번호를 두 번 입력해 주세요.').pack(anchor='w', pady=(0, 12))
        password, confirmation = tk.StringVar(), tk.StringVar()
        for title, variable in [('새 비밀번호', password), ('다시 입력', confirmation)]:
            ttk.Label(frame, text=title).pack(anchor='w')
            ttk.Entry(frame, textvariable=variable, show='●', width=40).pack(fill='x', pady=6)
        def save():
            if password.get() != confirmation.get():
                messagebox.showerror('비밀번호 확인', '두 비밀번호가 다릅니다.', parent=dialog)
                return
            try:
                auth = OperatorAuth(operator_path(self.path(), 'ssh' if self.mode.get() == '실제 운영' else 'mock'))
                if auth.path.exists():
                    protect(auth.path)
                auth.configure(password.get())
                dialog.destroy()
                messagebox.showinfo('설정 완료', '서버를 시작하고 새 비밀번호로 로그인해 주세요.', parent=self.root)
            except (ValueError, OSError) as exc:
                messagebox.showerror('설정하지 못했어요', str(exc), parent=dialog)
        ttk.Button(frame, text='비밀번호 저장', command=save).pack(anchor='e', pady=12)

    def access_keys(self, *, first_setup=False):
        if self.mode.get() != '실제 운영':
            messagebox.showinfo('실제 운영 선택', '체험 모드는 키를 만들지 않습니다. 사용 모드를 실제 운영으로 바꾸세요.', parent=self.root)
            return
        try:
            path = self.path()
            private_directory(path.parent)
            dialog = AccessKeyWindow(self.root, Settings(executor='ssh'), path, first_setup=first_setup)
            self.root.wait_window(dialog)
            return dialog.completed if first_setup else True
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror('접근키 관리', str(exc), parent=self.root)

    def ai_settings(self, *, start_after_save=False, first_setup=False):
        settings = Settings()
        values = settings.secrets()
        dialog = tk.Toplevel(self.root)
        dialog.title('2/2 · HAI-GPT 연결' if first_setup else 'HAI-GPT 연결 설정')
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=24)
        frame.pack(fill='both', expand=True)
        if start_after_save:
            ttk.Label(frame, text=('2/2 · HAI-GPT 연결\n키와 모델을 저장하고 시작을 누르면 관리 화면이 열립니다.' if first_setup else
                      '실제 운영에 필요한 HAI-GPT 설정입니다.\n저장하면 서버 시작을 계속 진행합니다.'), wraplength=480).pack(anchor='w', pady=(0, 12))
        key = tk.StringVar(value=values.get('HAIGPT_API_KEY', ''))
        model = tk.StringVar(value=values.get('HAIGPT_MODEL', 'gpt-6-luna'))
        for title, variable, hidden in [('HAI-GPT API 키', key, '●'), ('사용할 모델', model, '')]:
            ttk.Label(frame, text=title).pack(anchor='w')
            ttk.Entry(frame, textvariable=variable, show=hidden, width=45).pack(fill='x', pady=6)
        ttk.Label(frame, text=KEY_HELP, wraplength=480).pack(anchor='w', pady=(8, 4))
        ttk.Button(frame, text='키 발급 안내 열기', command=lambda: webbrowser.open(KEY_GUIDE)).pack(anchor='w')
        def save():
            try:
                save_ai_settings(key.get(), model.get())
            except (OSError, ValueError) as exc:
                messagebox.showerror('저장 실패', str(exc), parent=dialog)
                return
            dialog.destroy()
            if first_setup:
                self.real_setup_complete = True
            if start_after_save:
                self.start()
        ttk.Button(frame, text='저장하고 시작' if start_after_save else '설정 저장', command=save).pack(anchor='e', pady=12)

    def poll(self):
        while not self.messages.empty():
            messagebox.showerror('서버 오류', self.messages.get_nowait(), parent=self.root)
        if self.thread:
            if not self.thread.is_alive():
                self.thread = None
                self.controls(False)
                self.status.set('서버가 꺼져 있어요. 기록은 그대로 보관됩니다.')
                if self.closing:
                    self.root.destroy()
                    return
            elif self.server and self.server.started and not self.opened and not self.server.should_exit:
                self.opened = True
                try:
                    temporary = CONFIG.with_suffix('.tmp')
                    temporary.write_text(json.dumps({'mode': 'ssh' if self.mode.get() == '실제 운영' else 'mock', 'db': str(self.path().relative_to(ROOT)), 'real_setup_complete': self.real_setup_complete, 'monitor_host': self.monitor_host.get()}), encoding='utf-8')
                    protect(temporary)
                    temporary.replace(CONFIG)
                except (OSError, ValueError) as exc:
                    self.server.should_exit = True
                    messagebox.showerror('실행 설정 저장 실패', str(exc), parent=self.root)
                    self.root.after(200, self.poll)
                    return
                self.status.set('서버 실행 중 · http://127.0.0.1:8765')
                self.open_browser()
        self.root.after(200, self.poll)

    def close(self):
        if self.thread and self.thread.is_alive():
            if not self.server:
                messagebox.showinfo('서버 준비 중', '시작 준비가 끝난 뒤 창을 닫아 주세요.', parent=self.root)
                return
            if not messagebox.askyesno('서버 종료', '서버를 종료하고 이 창을 닫을까요? 진행 중인 작업이 있으면 끝날 때까지 기다립니다.', parent=self.root):
                return
            self.closing = True
            self.stop()
        else:
            self.root.destroy()


if __name__ == '__main__':
    if getattr(sys, 'frozen', False) and os.name == 'nt':
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    if len(sys.argv) == 3 and sys.argv[1] == '--self-check':
        if sys.stdout is None or sys.stderr is None:
            sys.stdout = sys.stderr = open(os.devnull, 'w', encoding='utf-8')
        from installone.web import source_digest
        import http.cookiejar
        import tempfile
        import time
        import urllib.error
        import urllib.request
        assert ROOT != ASSETS if getattr(sys, 'frozen', False) else ROOT == ASSETS
        assert (ASSETS / 'frontend/dist/index.html').is_file()
        assert (ASSETS / 'scripts/prepare_pc.ps1').is_file()
        with zipfile.ZipFile(ASSETS / 'pc-setup.zip') as archive:
            assert 'InstallONE-PC-Setup.exe' in archive.namelist()
        root = tk.Tk()
        root.withdraw()
        root.iconbitmap(default=str(ASSETS / 'assets/installone.ico'))
        root.destroy()
        with tempfile.TemporaryDirectory(prefix='self-check-', dir=private_directory(ROOT / 'runtime')) as temporary:
            server, url = build_server(Path(temporary) / 'check.sqlite3', port=0)
            thread = threading.Thread(target=server.run)
            thread.start()
            try:
                deadline = time.monotonic() + 15
                while not server.started:
                    if not thread.is_alive() or time.monotonic() > deadline:
                        raise RuntimeError('Bundled server did not start')
                    time.sleep(.05)
                port = server.servers[0].sockets[0].getsockname()[1]
                origin = f'http://127.0.0.1:{port}'
                client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
                api_headers = {}
                def request(path, body=None, headers=None):
                    data = json.dumps(body).encode() if body is not None else None
                    request_headers = {'Origin': origin, 'Content-Type': 'application/json', **api_headers, **(headers or {})}
                    return client.open(urllib.request.Request(origin + path, data=data, headers=request_headers), timeout=5)
                with request('/') as response:
                    assert b'<html' in response.read()
                try:
                    request('/api/catalog')
                    raise AssertionError('Anonymous catalog accepted')
                except urllib.error.HTTPError as exc:
                    assert exc.code == 401
                with request('/api/auth/status') as response:
                    api_headers['X-InstallONE-Token'] = json.load(response)['token']
                password = __import__('secrets').token_urlsafe(24)
                with request('/api/auth/setup', {'password': password, 'confirmation': password},
                             {'X-InstallONE-Setup': url.split('#setup=')[1]}):
                    pass
                with request('/api/auth/login', {'password': password}):
                    pass
                with request('/api/catalog') as response:
                    assert json.load(response)['server']['executor'] == 'mock'
                with request('/api/setup') as response:
                    assert json.load(response) == {'executable': True}
                for endpoint in ('/api/setup/keys', '/api/setup/kit'):
                    try:
                        request(endpoint, {})
                        raise AssertionError('Web key management is still exposed')
                    except urllib.error.HTTPError as exc:
                        assert exc.code == 404
            finally:
                server.should_exit = True
                thread.join(timeout=15)
                if thread.is_alive():
                    raise RuntimeError('Bundled server failed to stop')
        Path(sys.argv[2]).write_text(json.dumps({'ok': True, 'data_root': str(ROOT), 'source_sha256': source_digest(), 'http_login': True}), encoding='utf-8')
        raise SystemExit(0)
    private_directory(ROOT / 'runtime')
    log_path = ROOT / 'runtime/desktop.log'
    if log_path.exists():
        protect(log_path)
    with log_path.open('a', encoding='utf-8', buffering=1) as log:
        protect(log_path)
        sys.stdout = sys.stderr = log
        root = tk.Tk()
        root.withdraw()
        try:
            Desktop(root)
            root.deiconify()
            root.mainloop()
        except Exception as exc:
            import traceback
            traceback.print_exc()
            messagebox.showerror('InstallONE 시작 오류', f'서버 관리 창을 시작하지 못했어요.\n{exc}\n\n자세한 내용: runtime/desktop.log\n비밀번호와 작업 기록은 변경하지 않았습니다.', parent=root)
            root.destroy()
