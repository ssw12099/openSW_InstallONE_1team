"""One visible control window owns one localhost server; closing it stops that server."""
import json
from pathlib import Path
import queue
import socket
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from installone.maintenance import RecoveryRequired, backup_records, restore_records
from installone.security import OperatorAuth, private_directory, protect
from installone.settings import ROOT
from server import build_server

CONFIG = ROOT / 'runtime/launcher.json'


def load_config():
    if not CONFIG.exists():
        return {'mode': 'mock', 'db': 'runtime/mock.sqlite3'}
    protect(CONFIG)
    value = json.loads(CONFIG.read_text(encoding='utf-8'))
    if not isinstance(value, dict) or value.get('mode') not in ('mock', 'ssh') or not isinstance(value.get('db'), str):
        raise ValueError('runtime/launcher.json의 실행 설정을 확인해 주세요. mode는 mock 또는 ssh여야 합니다.')
    if not (ROOT / value['db']).resolve().is_relative_to((ROOT / 'runtime').resolve()):
        raise ValueError('기록 위치는 runtime 폴더 안이어야 합니다.')
    return value


class Desktop:
    def __init__(self, root):
        self.root, self.server, self.thread = root, None, None
        self.messages = queue.Queue()
        self.url, self.opened, self.closing = '', False, False
        config = load_config()
        self.mode, self.db = tk.StringVar(value='실제 운영' if config['mode'] == 'ssh' else '체험'), tk.StringVar(value=config['db'])
        self.status = tk.StringVar(value='서버가 꺼져 있어요. 시작을 누르면 관리 화면이 열려요.')
        root.title('InstallONE 서버 관리')
        root.geometry('650x470')
        root.minsize(570, 450)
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
        for title, action in [('기록 백업', self.backup), ('기록 복원', self.restore), ('비밀번호 재설정', self.reset_password)]:
            button = ttk.Button(tools, text=title, command=action)
            button.pack(side='left', padx=(0, 10))
            self.offline_buttons.append(button)
        ttk.Label(frame, text='백업·복원·비밀번호 재설정은 서버 종료 후 사용할 수 있어요.\n기록 백업에는 API 키·SSH 키·로그인 정보가 포함되지 않아요.\n이 창을 닫으면 서버도 종료돼요. 브라우저만 닫으면 서버는 계속 실행돼요.', wraplength=590).pack(anchor='w', pady=14)
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(200, self.poll)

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

    def controls(self, running):
        self.modes.configure(state='disabled' if running else 'readonly')
        self.choose.configure(state='disabled' if running else 'normal')
        self.start_button.configure(state='disabled' if running else 'normal')
        self.stop_button.configure(state='normal' if running else 'disabled')
        for button in self.offline_buttons:
            button.configure(state='disabled' if running else 'normal')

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
            private_directory(path.parent)
            temporary = CONFIG.with_suffix('.tmp')
            temporary.write_text(json.dumps({'mode': 'ssh' if real else 'mock', 'db': str(path.relative_to(ROOT))}), encoding='utf-8')
            protect(temporary)
            temporary.replace(CONFIG)
        except (OSError, ValueError) as exc:
            messagebox.showerror('실행 설정 확인', str(exc), parent=self.root)
            return
        self.controls(True)
        self.opened, self.server = False, None
        self.status.set('안전한 실행 권한을 확인하고 있어요. 처음에는 1~2분 걸릴 수 있어요.')
        def run():
            try:
                self.server, self.url = build_server(path, 'haigpt' if real else 'mock', 'ssh' if real else 'mock')
                self.server.run()
            except (Exception, SystemExit) as exc:
                self.messages.put(str(exc) or '서버 시작에 실패했습니다. runtime/desktop.log를 확인하세요.')
        self.thread = threading.Thread(target=run)
        self.thread.start()

    def open_browser(self):
        if self.server and self.server.started and not self.server.should_exit:
            # Only the very first setup uses a one-time link. Normal access is always the plain URL.
            url = self.url if not (self.path().parent / 'operator.json').exists() else 'http://127.0.0.1:8765/'
            webbrowser.open(url)
        else:
            messagebox.showinfo('서버 준비', '서버 시작을 누르고 준비가 끝날 때까지 기다려 주세요.', parent=self.root)

    def stop(self):
        if self.server:
            self.server.should_exit = True
            self.status.set('서버를 종료하고 있어요. 진행 중인 작업이 있으면 안전하게 마칠 때까지 기다립니다.')
            self.stop_button.configure(state='disabled')
        else:
            messagebox.showinfo('서버 준비 중', '권한 확인이 끝난 뒤 종료할 수 있어요.', parent=self.root)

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
        dialog.title('담당자 비밀번호 재설정')
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=24)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='이 Windows 담당자 계정의 권한으로 재설정해요.\n실습실·PC·작업 기록은 유지하고 기존 로그인은 종료합니다.\n12자 이상인 새 비밀번호를 두 번 입력해 주세요.').pack(anchor='w', pady=(0, 12))
        password, confirmation = tk.StringVar(), tk.StringVar()
        for title, variable in [('새 비밀번호', password), ('다시 입력', confirmation)]:
            ttk.Label(frame, text=title).pack(anchor='w')
            ttk.Entry(frame, textvariable=variable, show='●', width=40).pack(fill='x', pady=6)
        def save():
            if password.get() != confirmation.get():
                messagebox.showerror('비밀번호 확인', '두 비밀번호가 다릅니다.', parent=dialog)
                return
            try:
                auth = OperatorAuth(self.path().parent / 'operator.json')
                if auth.path.exists():
                    protect(auth.path)
                auth.configure(password.get())
                dialog.destroy()
                messagebox.showinfo('설정 완료', '서버를 시작하고 새 비밀번호로 로그인해 주세요.', parent=self.root)
            except (ValueError, OSError) as exc:
                messagebox.showerror('설정하지 못했어요', str(exc), parent=dialog)
        ttk.Button(frame, text='비밀번호 저장', command=save).pack(anchor='e', pady=12)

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
                self.status.set('서버 실행 중 · http://127.0.0.1:8765')
                self.open_browser()
        self.root.after(200, self.poll)

    def close(self):
        if self.thread and self.thread.is_alive():
            if not self.server:
                messagebox.showinfo('서버 준비 중', '권한 확인이 끝난 뒤 창을 닫아 주세요.', parent=self.root)
                return
            if not messagebox.askyesno('서버 종료', '서버를 종료하고 이 창을 닫을까요? 진행 중인 작업이 있으면 끝날 때까지 기다립니다.', parent=self.root):
                return
            self.closing = True
            self.stop()
        else:
            self.root.destroy()


if __name__ == '__main__':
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
