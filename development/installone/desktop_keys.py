"""Local key controls; no HTTP endpoint and no private-key export."""
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .onboarding import controller_keys, create_controller_key, kit, local_addresses, stage_file
from .security import protect
from .storage import Store


PURPOSES = {
    '새 실습실 PC 준비': 'prepare',
    '기존 PC에 관리 PC 추가': 'add_controller',
    '키 교체 · 이전 키를 유지하고 새 키 등록': 'rotate_controller',
    '선택한 키의 접근권한 회수': 'revoke_controller',
}


def key_status(info, device, key):
    report = info['reports'].get(device['device_uuid'])
    if report and report.get('revoked_fingerprint') == key['fingerprint']:
        return '회수 확인'
    active = info['assignments'].get(device['credential_id']) == key['id']
    known = active or bool(report and key['fingerprint'] in report['fingerprints'])
    requested = info['revocations'].get(key['fingerprint'])
    if known and requested and (not report or report['reported_at'] < requested):
        return '회수 대기 · 결과 파일 필요'
    if known:
        return '연결 확인' if active and device['readiness'].get('status') == 'ready' else '등록됨 · 연결 확인 필요'
    return '등록되지 않음' if report else '적용 여부 미확인'


class AccessKeyWindow(tk.Toplevel):
    def __init__(self, parent, settings, db_path, *, first_setup=False, saved_address="", on_prepared=None):
        super().__init__(parent)
        self.on_prepared = on_prepared
        self.completed = False
        self.settings, self.db_path = settings, Path(db_path)
        self.info = {'keys': [], 'reports': {}, 'assignments': {}, 'revocations': {}}
        self.title('1/2 · 연결 준비' if first_setup else 'InstallONE 연결 준비 · 접근키 관리')
        width = min(920, self.winfo_screenwidth() - 48)
        height = min(730, int(self.winfo_screenheight() * .85))
        self.geometry(f'{width}x{height}')
        self.minsize(min(width, 740), min(height, 460))
        self.transient(parent)
        self.grab_set()
        footer = ttk.Frame(self, padding=(20, 8))
        footer.pack(side='bottom', fill='x')
        ttk.Button(footer, text='다음: HAI-GPT 연결' if first_setup else '닫기',
                   command=self.finish_setup if first_setup else self.destroy).pack(anchor='e')
        body = ttk.Frame(self)
        body.pack(fill='both', expand=True)
        canvas = tk.Canvas(body, highlightthickness=0, background=ttk.Style(self).lookup('TFrame', 'background'))
        scrollbar = ttk.Scrollbar(body, command=canvas.yview)
        scrollbar.pack(side='right', fill='y')
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side='left', fill='both', expand=True)
        frame = ttk.Frame(canvas, padding=20)
        page = canvas.create_window(0, 0, window=frame, anchor='nw')
        frame.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(page, width=event.width))
        self.bind('<MouseWheel>', lambda event: canvas.yview_scroll(-(event.delta // 120), 'units'))
        wrap = min(680, width - 65)
        ttk.Label(frame, text='1/2 · 연결 준비' if first_setup else '연결 준비 · 접근키 관리', font=('맑은 고딕', 17, 'bold')).pack(anchor='w')
        ttk.Label(frame, text='키는 이 Windows 관리 계정에서 관리합니다. 개인키는 이 PC에만 보관하며 내보내지 않습니다.\n'
                  '준비 ZIP에는 공개키만 포함됩니다.', wraplength=wrap).pack(anchor='w', pady=8)
        self.key_id, self.previous, self.address = tk.StringVar(), tk.StringVar(), tk.StringVar(value=saved_address)
        self.purpose = tk.StringVar(value=next(iter(PURPOSES)))
        self.include_monitor = tk.BooleanVar(value=True)
        self.fingerprint, self.notice = tk.StringVar(), tk.StringVar()
        ttk.Label(frame, text='관리 PC 키').pack(anchor='w')
        self.keys = ttk.Combobox(frame, textvariable=self.key_id, state='readonly')
        self.keys.pack(fill='x', pady=4)
        self.keys.bind('<<ComboboxSelected>>', lambda _: self.run(self.show_key))
        ttk.Label(frame, textvariable=self.fingerprint, wraplength=wrap).pack(anchor='w')
        actions = ttk.Frame(frame)
        actions.pack(fill='x', pady=8)
        ttk.Button(actions, text='새 키 만들기', command=lambda: self.run(self.new_key)).pack(side='left')
        ttk.Button(actions, text='공개키 저장', command=lambda: self.run(self.export_public)).pack(side='left', padx=8)
        ttk.Button(actions, text='상태 새로고침', command=lambda: self.run(self.refresh)).pack(side='left')
        fields = ttk.Frame(frame)
        fields.pack(fill='x', pady=4)
        fields.columnconfigure(0, weight=1)
        fields.columnconfigure(1, weight=1)
        ttk.Label(fields, text='연결 목적').grid(row=0, column=0, sticky='w')
        purposes = ttk.Combobox(fields, textvariable=self.purpose, values=list(PURPOSES), state='readonly', width=40)
        purposes.grid(row=1, column=0, sticky='ew', padx=(0, 12))
        purposes.bind('<<ComboboxSelected>>', lambda _: self.show_purpose())
        ttk.Label(fields, text='관리 PC 주소 · 직접 선택').grid(row=0, column=1, sticky='w')
        self.addresses = ttk.Combobox(fields, textvariable=self.address, state='readonly')
        self.addresses.grid(row=1, column=1, sticky='ew')

        self.monitor_options = ttk.Frame(fields, padding=(10, 6), relief='solid', borderwidth=1)
        self.monitor_options.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(10, 0))
        ttk.Style(self).configure('MonitorSetup.TCheckbutton', font=('맑은 고딕', 12, 'bold'), padding=(2, 4))
        ttk.Checkbutton(self.monitor_options, text='대상 PC에 화면 모니터링 프로그램 설치',
                        variable=self.include_monitor, style='MonitorSetup.TCheckbutton').pack(anchor='w')
        ttk.Label(self.monitor_options, wraplength=wrap - 20,
                  text='화면 공유는 대상 PC 사용자가 동의한 후에 시작됩니다.\n'
                       '프로그램 설치 관리만 사용할 PC라면 체크를 해제하세요.').pack(anchor='w', padx=6)
        ttk.Label(frame, text='대상 PC와 통신할 수 있는 관리 PC 주소를 선택하세요. 고정 주소 또는 DHCP 예약으로 유지하세요.',
                  wraplength=wrap).pack(anchor='w', pady=6)
        ttk.Label(frame, text='교체할 이전 키 · 키 교체할 때만 선택').pack(anchor='w')
        self.previous_keys = ttk.Combobox(frame, textvariable=self.previous, state='disabled')
        self.previous_keys.pack(fill='x', pady=4)
        ttk.Button(frame, text='준비 도구 ZIP 저장', command=lambda: self.run(self.save_kit)).pack(anchor='w', pady=8)
        ttk.Label(frame, text='키 교체: 새 키 등록 도구 실행 → 결과 파일 등록 → 전체 연결 확인 → 이전 키 회수 순서입니다.\n'
                  '회수 도구를 저장하는 것만으로 권한이 회수되지는 않습니다. 대상 PC에서 실행하고 결과 파일을 가져오세요.\n'
                  '기존 SSH 세션은 자동 종료되지 않습니다. 진행 중인 설치를 마친 뒤 대상 PC에서 실행하세요.',
                  wraplength=wrap).pack(anchor='w', pady=5)
        ttk.Label(frame, text='선택한 기록 파일의 PC별 적용 상태').pack(anchor='w')
        table_frame = ttk.Frame(frame)
        table_frame.pack(fill='both', expand=True, pady=5)
        self.table = ttk.Treeview(table_frame, columns=('pc', 'address', 'status', 'time'), show='headings', height=5)
        for column, title, width in [('pc', '실습실 / 좌석', 180), ('address', 'PC 주소', 135),
                                     ('status', '선택한 키의 상태', 240), ('time', '결과 파일 확인 (UTC)', 210)]:
            self.table.heading(column, text=title)
            self.table.column(column, width=width, minwidth=90)
        scroll = ttk.Scrollbar(table_frame, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.table.pack(fill='both', expand=True)
        ttk.Label(frame, textvariable=self.notice, wraplength=wrap).pack(anchor='w', pady=4)
        ttk.Label(frame, text=('키와 관리 PC 주소를 선택해 준비 ZIP을 저장한 뒤 다음으로 넘어가세요. PC 등록 전에는 실제 설치할 수 없습니다.' if first_setup else
                  '저장한 ZIP을 대상 PC에서 실행하세요. 결과 pc-번호.json은 웹의 PC 연결에서 등록합니다.'),
                  wraplength=wrap).pack(anchor='w')
        self.run(self.refresh)

    def finish_setup(self):
        self.completed = True
        self.destroy()

    def destroy(self):
        super().destroy()
        # Release Tcl variables on the UI thread before server workers resume.
        for name in ('key_id', 'previous', 'address', 'purpose', 'fingerprint', 'notice'):
            setattr(self, name, None)

    def run(self, action):
        self.notice.set('')
        try:
            action()
        except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as exc:
            messagebox.showerror('접근키 작업 확인', str(exc), parent=self)

    def selected(self):
        key = next((key for key in self.info['keys'] if key['id'] == self.key_id.get()), None)
        if not key:
            raise ValueError('관리 PC 키를 선택하세요. 사용할 기존 키가 없을 때만 새 키를 만드세요.')
        return key

    def refresh(self):
        self.info = controller_keys(self.settings)
        identifiers = [key['id'] for key in self.info['keys']]
        self.keys.configure(values=identifiers)
        if self.key_id.get() not in identifiers:
            self.key_id.set(identifiers[0] if len(identifiers) == 1 else '')
        addresses = local_addresses()
        self.addresses.configure(values=addresses)
        if self.address.get() not in addresses:
            self.address.set(addresses[0] if len(addresses) == 1 else '')
        self.show_key()

    def show_purpose(self):
        if PURPOSES[self.purpose.get()] == 'prepare':
            self.monitor_options.grid()
        else:
            self.monitor_options.grid_remove()
        self.previous_keys.configure(state='readonly' if PURPOSES[self.purpose.get()] == 'rotate_controller' else 'disabled')

    def show_key(self):
        previous = [key['id'] for key in self.info['keys'] if key['id'] != self.key_id.get()]
        self.previous_keys.configure(values=previous)
        if self.previous.get() not in previous:
            self.previous.set('')
        self.show_purpose()
        self.table.delete(*self.table.get_children())
        if not self.info['keys']:
            self.fingerprint.set('아직 키가 없습니다. 새 키 만들기부터 시작하세요.')
            return
        if not self.key_id.get():
            self.fingerprint.set('키가 여러 개입니다. 기존 PC를 다시 준비한다면 처음 준비할 때 사용한 키를 선택하세요.')
            return
        key = self.selected()
        self.fingerprint.set(key['fingerprint'])
        if self.db_path.exists():
            protect(self.db_path)
            with closing(sqlite3.connect(self.db_path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                db.row_factory = sqlite3.Row
                labs = dict(db.execute('SELECT id,name FROM labs UNION SELECT id,name FROM archived_labs'))
                for device in Store.devices(db):
                    report = self.info['reports'].get(device['device_uuid'], {})
                    self.table.insert('', 'end', values=(f"{labs.get(device['lab_id'], '')} / {device['seat']}번",
                        device['host'], key_status(self.info, device, key), report.get('reported_at', '미확인')))

    def new_key(self):
        if not messagebox.askyesno('새 키 만들기', '새 관리 PC 키를 만들까요? 기존 키와 대상 PC의 연결은 유지됩니다.', parent=self):
            return
        result = create_controller_key(self.settings)
        self.key_id.set(result['key_id'])
        self.refresh()
        self.notice.set('새 키를 만들었습니다. 대상 PC에 등록하기 전에는 사용할 수 없습니다.')

    @staticmethod
    def write_file(destination, content):
        path = Path(destination)
        temporary = stage_file(path.parent, content)
        try:
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def export_public(self):
        key = self.selected()
        destination = filedialog.asksaveasfilename(parent=self, title='공개키 저장', initialfile=key['id'] + '.pub',
                                                  defaultextension='.pub', filetypes=[('공개키', '*.pub')])
        if destination:
            self.write_file(destination, (key['public_key'] + '\n').encode('ascii'))
            self.notice.set('공개키를 저장했습니다. 개인키는 포함하지 않습니다.')

    def save_kit(self):
        key = self.selected()
        mode = PURPOSES[self.purpose.get()]
        address = self.address.get()
        if address not in local_addresses():
            raise ValueError('대상 PC와 통신할 관리 PC 주소를 선택하세요.')
        previous = self.previous.get() if mode == 'rotate_controller' else None
        if mode == 'rotate_controller' and (not previous or previous == key['id']):
            raise ValueError('새 키와 서로 다른 이전 키를 선택하세요.')
        if mode == 'revoke_controller' and not messagebox.askyesno('접근권한 회수 도구',
                f"이 키의 회수 도구를 만들까요?\n{key['id']}\n{key['fingerprint']}\n\n"
                '대상 PC에서 실행하면 이 키로 새로 접속할 수 없습니다. 다른 키의 연결을 먼저 확인하세요.', parent=self):
            return
        destination = filedialog.asksaveasfilename(parent=self, title='준비 도구 ZIP 저장',
            initialfile='InstallONE-PC-setup.zip', defaultextension='.zip', filetypes=[('준비 도구 ZIP', '*.zip')])
        if not destination:
            return
        monitor_host = address if mode == 'prepare' and self.include_monitor.get() else None
        content = kit(
            self.settings,
            address,
            mode=mode,
            key_id=key['id'],
            previous_key_id=previous,
            monitor_host=monitor_host,
        )
        self.write_file(destination, content)
        if self.on_prepared and mode == "prepare":
            self.on_prepared(address, monitor_host is not None)
        self.refresh()
        self.notice.set(('모니터링 수신 설정은 서버 시작 시 적용됩니다. ' if monitor_host else '') + '준비 ZIP을 저장했습니다. 대상 PC에서 실행한 뒤 결과 파일을 가져와야 적용 상태가 반영됩니다.')
