"""Explicit, local-only GUI for the same reviewed Windows preparation script."""
import base64
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from pydantic import Field, field_validator
from installone.onboarding import KIT_DATA, Enrollment, SetupInput, key_fingerprint
from installone.security import private_directory
from installone.settings import ASSETS
from installone.monitor_identity import (
    create_identity,
    public_identity,
)
from installone.monitor_install import (
    validate_bundle,
    install_monitor_agent,
    find_installed_agent,
    create_monitor_shortcut,
)


class KitConfig(SetupInput):
    public_key: str = Field(pattern=r'^ssh-ed25519 [A-Za-z0-9+/]{68}$')
    previous_public_key: str | None = Field(default=None, pattern=r'^ssh-ed25519 [A-Za-z0-9+/]{68}$')

    @field_validator('public_key', 'previous_public_key')
    @classmethod
    def key(cls, value):
        return Enrollment.public_key(value) if value is not None else None


def load_config(path):
    if path.stat().st_size > 4096:
        raise ValueError('준비 설정 파일이 너무 큽니다.')
    return KitConfig.model_validate_json(path.read_text(encoding='utf-8-sig')).model_dump(exclude_none=True)


def preparation_script(config, seat, output):
    config = KitConfig.model_validate(config).model_dump(exclude_none=True)
    if type(seat) is not int or not 1 <= seat <= 10000:
        raise ValueError('좌석 번호는 1~10000입니다.')
    output = Path(output).resolve(strict=True)
    if not output.is_dir():
        raise ValueError('등록 파일을 저장할 폴더를 선택하세요.')
    config.update(seat=seat, approved=True, output_directory=str(output))
    encoded = base64.b64encode(json.dumps(config).encode()).decode()
    prefix = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)\n"
    prefix += "$setup = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + encoded + "')) | ConvertFrom-Json\n"
    return (prefix + (ASSETS / 'scripts/prepare_pc.ps1').read_text(encoding='utf-8-sig')).encode('utf-8-sig')


def powershell_environment():
    return {k: v for k, v in os.environ.items() if k.upper() != 'PSMODULEPATH'}


class Preparation:
    def __init__(self, root, config, folder):
        self.root, self.config = root, config
        self.package_folder = Path(folder)
        self.monitor_agent = None
        self.running = False
        self.messages = queue.Queue()
        self.seat = tk.StringVar(value='1')
        output_folder = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(folder)
        self.folder = tk.StringVar(value=str(output_folder))
        root.title('InstallONE 대상 PC 준비')
        root.geometry('780x640')
        root.minsize(700, 560)
        style = ttk.Style(root)
        style.configure('.', font=('맑은 고딕', 10))
        style.configure('SetupResult.TLabel', font=('맑은 고딕', 12, 'bold'))
        style.configure('SetupError.TLabel', foreground='#b42318', font=('맑은 고딕', 12, 'bold'))
        style.configure('SetupDone.TLabel', foreground='#167443', font=('맑은 고딕', 12, 'bold'))
        frame = ttk.Frame(root, padding=22)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='대상 PC 연결 준비', font=('맑은 고딕', 19, 'bold')).pack(anchor='w')
        fingerprint = key_fingerprint(config['public_key'])
        purpose = {'prepare': '새 PC 준비', 'add_controller': '관리 PC 추가', 'rotate_controller': '교체용 새 키 등록', 'revoke_controller': '관리 PC 접근권한 회수'}[config['mode']]
        ttk.Label(frame, text=f"{purpose} · 관리 PC {config['controller_ip']}\n공개키 {fingerprint}", wraplength=660).pack(anchor='w', pady=12)
        note = '처음 준비하는 PC도 사용할 수 있습니다. 기존 SSH·키를 백업하고 접속 설정을 InstallONE용으로 전환합니다.' if config['mode'] == 'prepare' else '관리 PC 공개키·허용 주소를 변경합니다. 실행 중인 설치 작업을 먼저 마치세요.'
        ttk.Label(frame, text=f'승인된 대상 PC에서 실행하세요. 관리 PC에서는 실행할 수 없습니다.\n{note}\n실패 시 일부 변경이 남을 수 있습니다.', wraplength=660).pack(anchor='w')
        row = ttk.Frame(frame)
        row.pack(fill='x', pady=12)
        ttk.Label(row, text='좌석 번호').pack(side='left', padx=(0, 10))
        self.number = ttk.Entry(row, textvariable=self.seat, width=10)
        self.number.pack(side='left')
        self.select = ttk.Button(row, text='등록 파일 저장 폴더', command=self.choose)
        self.select.pack(side='left', padx=16)
        ttk.Label(frame, textvariable=self.folder, wraplength=660).pack(anchor='w')
        self.start = ttk.Button(frame, text='변경 내용을 확인하고 준비 시작', command=self.run)
        self.start.pack(anchor='w', pady=12)

        self.monitor_button = ttk.Button(
            frame,
            text='화면 공유 프로그램 열기',
            command=self.open_monitor,
            state='disabled',
        )
        self.monitor_button.pack(anchor='w', pady=(0, 8))
        self.progress = ttk.Progressbar(frame, mode='indeterminate')
        self.progress.pack(fill='x')
        self.result = tk.StringVar(value='준비 전')
        self.detail = tk.StringVar()
        self.result_label = ttk.Label(frame, textvariable=self.result, style='SetupResult.TLabel')
        self.result_label.pack(anchor='w', pady=(12, 4))
        self.detail_label = ttk.Label(frame, textvariable=self.detail, wraplength=720)
        self.detail_label.pack(fill='x', pady=(0, 8))
        ttk.Label(frame, text='진행 기록').pack(anchor='w', pady=(0, 4))
        log_frame = ttk.Frame(frame)
        log_frame.pack(fill='both', expand=True)
        self.log = tk.Text(log_frame, height=7, wrap='word', state='disabled', font=('맑은 고딕', 10),
                           padx=12, pady=10, spacing1=3, spacing3=4, relief='solid', borderwidth=1)
        scroll = ttk.Scrollbar(log_frame, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.tag_configure('error', foreground='#b42318')
        scroll.pack(side='right', fill='y')
        self.log.pack(side='left', fill='both', expand=True)
        frame.bind('<Configure>', lambda event: self.detail_label.configure(wraplength=max(200, event.width - 44)))
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.restore_monitor()
        root.after(150, self.poll)

    def restore_monitor(self):
        if self.config['mode'] != 'prepare':
            return
        try:
            self.monitor_agent = find_installed_agent(self.config['controller_ip'])
            if self.monitor_agent is not None:
                self.monitor_button.configure(state='normal')
                try:
                    create_monitor_shortcut(self.monitor_agent)
                except (OSError, subprocess.SubprocessError) as exc:
                    self.messages.put(('line', f'바로가기 생성 실패: {exc}'))
        except (OSError, ValueError, KeyError) as exc:
            self.messages.put(('line', f'기존 화면 공유 프로그램 확인 실패: {exc}'))

    def open_monitor(self):
        if self.running or self.monitor_agent is None:
            return

        try:
            subprocess.Popen(
                [str(self.monitor_agent)],
                cwd=self.monitor_agent.parent,
            )
        except OSError as exc:
            messagebox.showerror(
                'Monitoring agent',
                str(exc),
                parent=self.root,
            )

    def choose(self):
        chosen = filedialog.askdirectory(parent=self.root, initialdir=self.folder.get())
        if chosen:
            self.folder.set(chosen)

    def run(self):
        if self.running:
            return
        try:
            seat = int(self.seat.get())
            output = Path(self.folder.get()).resolve(strict=True)
            script = preparation_script(self.config, seat, output)

            include_monitor = (
                self.config['mode'] == 'prepare'
                and validate_bundle(
                    self.package_folder,
                    self.config['controller_ip'],
                )
            )

            if include_monitor:
                destination = (
                    Path(os.environ['LOCALAPPDATA'])
                    / 'InstallONE-Monitor'
                )
                if destination.exists():
                    raise ValueError(
                        'Monitoring agent already installed.'
                    )
        except (ValueError, OSError) as exc:
            messagebox.showerror('입력 확인', str(exc), parent=self.root)
            return
        action = '접근권한을 회수합니다' if self.config['mode'] == 'revoke_controller' else '연결 설정을 준비합니다'
        changes = ('\n기존 SSH 설정·키·관련 방화벽을 백업하고 관리 PC 전용으로 전환합니다.\n기존 SSH 접속은 끊기며, 이전 비밀번호·키로 접속하지 못할 수 있습니다.\n학교 정책과 다른 앱 규칙은 변경하지 않습니다.'
                   if self.config['mode'] == 'prepare' else '')
        if include_monitor:
            changes += '\n화면 모니터링 프로그램도 설치합니다. 화면 공유는 별도 동의 후 시작됩니다.'
        if not messagebox.askyesno('PC 설정 변경 승인', f'{seat}번 PC의 {action}.\n관리 PC: {self.config["controller_ip"]}{changes}\n학교 또는 VM 관리자의 승인을 받았고 표시된 공개키가 맞는지 확인했나요?\n진행 중에는 창을 닫을 수 없습니다.', parent=self.root):
            return
        self.running = True
        self.monitor_button.configure(state='disabled')
        self.result.set('연결 준비 중…')
        self.detail.set('완료될 때까지 창을 닫지 마세요.')
        self.result_label.configure(style='SetupResult.TLabel')
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')
        for widget in (self.number, self.select, self.start):
            widget.configure(state='disabled')
        self.progress.start()

        def worker():
            try:
                with tempfile.TemporaryDirectory(prefix='InstallONE-setup-') as temporary:
                    folder = private_directory(Path(temporary))
                    path = folder / 'Prepare-PC.ps1'
                    path.write_bytes(script)
                    environment = powershell_environment()
                    command = [str(Path(os.environ['WINDIR']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'),
                               '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(path)]
                    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                          text=True, encoding='utf-8', errors='replace', env=environment,
                                          creationflags=subprocess.CREATE_NO_WINDOW) as process:
                        failure = ''
                        for line in process.stdout:
                            if line.startswith('준비를 마치지 못했습니다: '):
                                failure = line.removeprefix('준비를 마치지 못했습니다: ').strip()
                            self.messages.put(('line', line))
                        code = process.wait()
                    if code:
                        raise ValueError(failure or '준비 도구가 중단되었습니다. 아래 진행 기록에서 원인을 확인하세요. 이미 변경한 Windows 설정은 자동 복원되지 않습니다.')
                    record = output / f'pc-{seat}.json'
                    Enrollment.model_validate_json(record.read_text(encoding='utf-8-sig'))

                    if include_monitor:
                        try:
                            agent = install_monitor_agent(
                                self.package_folder,
                                self.config['controller_ip'],
                            )
                            import json

                            identity = create_identity(
                                agent.parent / 'identity'
                            )

                            receipt = json.loads(
                                record.read_text(
                                    encoding='utf-8-sig'
                                )
                            )

                            receipt['monitor_public_key'] = (
                                public_identity(identity)
                            )

                            Enrollment.model_validate(receipt)

                            from uuid import UUID

                            device_uuid = str(
                                UUID(receipt['device_uuid'])
                            )

                            device_config = (
                                agent.parent / 'identity' / 'device.json'
                            )

                            with device_config.open(
                                'x', encoding='utf-8'
                            ) as stream:
                                json.dump(
                                    {'device_uuid': device_uuid},
                                    stream,
                                )

                            from installone.security import protect_tree

                            protect_tree(device_config.parent)

                            temporary = record.with_suffix(
                                '.monitor.tmp'
                            )

                            try:
                                with temporary.open(
                                    'x', encoding='utf-8'
                                ) as stream:
                                    json.dump(
                                        receipt,
                                        stream,
                                        ensure_ascii=False,
                                        indent=2,
                                    )

                                temporary.replace(record)

                            finally:
                                temporary.unlink(
                                    missing_ok=True
                                )

                            self.messages.put(('monitor', agent))
                            try:
                                create_monitor_shortcut(agent)
                            except (OSError, subprocess.SubprocessError) as exc:
                                self.messages.put(('line', f'바로가기 생성 실패: {exc}'))
                        except Exception as exc:
                            self.messages.put((
                                'line',
                                f'Monitoring installation failed: {exc}',
                            ))
                    self.messages.put(('done', f'준비 완료: {record}\n이 파일을 관리 PC의 PC 연결 화면에서 등록하세요.'))
            except Exception as exc:
                self.messages.put(('error', str(exc)))
        threading.Thread(target=worker, daemon=False).start()

    def poll(self):
        while not self.messages.empty():
            kind, message = self.messages.get_nowait()
            if kind == 'line':
                self.log.configure(state='normal')
                self.log.insert('end', message.rstrip() + '\n', 'error' if message.startswith('준비를 마치지 못했습니다: ') else '')
                self.log.see('end')
                self.log.configure(state='disabled')
            if kind == 'monitor':
                self.monitor_agent = message
                self.monitor_button.configure(state='normal')

            if kind in ('done', 'error'):
                self.running = False
                if self.monitor_agent is not None:
                    self.monitor_button.configure(state='normal')
                self.progress.stop()
                for widget in (self.number, self.select, self.start):
                    widget.configure(state='normal')
                self.result.set('준비 완료' if kind == 'done' else '준비가 중단되었습니다')
                self.detail.set(message)
                self.result_label.configure(style='SetupDone.TLabel' if kind == 'done' else 'SetupError.TLabel')
        self.root.after(150, self.poll)

    def close(self):
        if self.running:
            messagebox.showinfo('준비 진행 중', '진행 결과가 나올 때까지 기다려 주세요. 강제 종료하면 일부 설정이 남을 수 있습니다.', parent=self.root)
        else:
            self.root.destroy()


if __name__ == '__main__':
    if getattr(sys, 'frozen', False) and os.name == 'nt':
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    root = tk.Tk()
    root.withdraw()
    try:
        root.iconbitmap(default=str(ASSETS / 'assets/pc-setup.ico'))
        if len(sys.argv) == 3 and sys.argv[1] == '--self-check':
            assert (ASSETS / 'scripts/prepare_pc.ps1').is_file()
            Path(sys.argv[2]).write_text(json.dumps({'ok': True, 'frozen': bool(getattr(sys, 'frozen', False))}), encoding='utf-8')
            root.destroy()
        else:
            folder = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else ASSETS
            package = folder / KIT_DATA
            if not package.exists():
                package = folder
            Preparation(root, load_config(package / 'setup.json'), package)
            root.deiconify()
            root.mainloop()
    except Exception as exc:
        messagebox.showerror('준비 도구 시작 오류', f'{exc}\n관리 PC에서 받은 ZIP 전체를 새 폴더에 풀어 실행하세요.', parent=root)
        root.destroy()
