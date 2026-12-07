import json
import ssl
import sys
import threading
import tkinter as tk

from pathlib import Path
from tkinter import ttk, messagebox
from uuid import UUID

import httpx

from monitor_agent import server_url
from monitor_capture import capture_screen


def application_folder():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent

    return Path(__file__).resolve().parent


def load_config(folder):
    folder = Path(folder)

    config = json.loads(
        (folder / "monitor-config.json").read_text(
            encoding="utf-8-sig"
        )
    )

    url = server_url(config["server_host"])

    if config["server_port"] != 8766:
        raise ValueError("Invalid server port.")

    if config["certificate"] != "monitor-cert.pem":
        raise ValueError("Invalid certificate filename.")

    certificate = folder / "monitor-cert.pem"

    context = ssl.create_default_context(
        cafile=str(certificate)
    )

    return url, context


class MonitorAgentGUI:

    def __init__(self, root):
        self.root = root
        self.root.title("InstallONE 화면 공유")
        self.root.geometry("540x440")
        self.root.resizable(False, False)

        self.stop_event = threading.Event()
        self.worker = None
        self.closing = False

        self.device_id = tk.StringVar()
        self.device_uuid = tk.StringVar()
        self.revision = tk.StringVar(value="1")
        self.token = tk.StringVar()

        self.status = tk.StringVar(
            value="화면 공유 대기 중"
        )

        self.frame_count = tk.StringVar(value="0")

        frame = ttk.Frame(root, padding=20)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text="InstallONE 모니터링",
            font=("맑은 고딕", 18, "bold"),
        ).pack(anchor="w")

        ttk.Label(
            frame,
            text="승인된 대상 PC 화면 공유",
        ).pack(anchor="w", pady=(0, 15))

        self.url = None
        self.context = None

        try:
            self.url, self.context = load_config(
                application_folder()
            )
        except Exception:
            self.status.set("접속 설정 또는 인증서 확인 필요")

        ttk.Label(
            frame,
            text=f"관리 서버: {self.url or '미설정'}",
        ).pack(anchor="w", pady=5)

        self.entries = []

        for label, variable in (
            ("PC ID", self.device_id),
            ("PC UUID", self.device_uuid),
            ("등록 버전", self.revision),
            ("연결 토큰", self.token),
        ):
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=4)

            ttk.Label(
                row,
                text=label,
                width=12,
            ).pack(side="left")

            entry = ttk.Entry(
                row,
                textvariable=variable,
                show="*" if variable is self.token else "",
            )

            entry.pack(side="left", fill="x", expand=True)
            self.entries.append(entry)

        ttk.Separator(frame).pack(fill="x", pady=12)

        ttk.Label(
            frame,
            textvariable=self.status,
            font=("맑은 고딕", 11, "bold"),
        ).pack(anchor="w")

        count_row = ttk.Frame(frame)
        count_row.pack(fill="x", pady=5)

        ttk.Label(
            count_row,
            text="전송한 화면:",
        ).pack(side="left")

        ttk.Label(
            count_row,
            textvariable=self.frame_count,
        ).pack(side="left", padx=8)

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=10)

        self.start_button = ttk.Button(
            buttons,
            text="화면 공유 시작",
            command=self.start,
        )
        self.start_button.pack(
            side="left", fill="x", expand=True, padx=4
        )

        self.stop_button = ttk.Button(
            buttons,
            text="공유 중지",
            command=self.stop,
            state="disabled",
        )
        self.stop_button.pack(
            side="left", fill="x", expand=True, padx=4
        )

        ttk.Label(
            frame,
            text="화면은 저장하지 않으며 언제든 중지할 수 있습니다.",
            wraplength=480,
        ).pack(anchor="w")

        self.root.protocol(
            "WM_DELETE_WINDOW", self.close
        )

    def controls(self, running):
        for entry in self.entries:
            entry.configure(
                state="disabled" if running else "normal"
            )

        self.start_button.configure(
            state="disabled" if running else "normal"
        )

        self.stop_button.configure(
            state="normal" if running else "disabled"
        )

    def start(self):
        if self.worker and self.worker.is_alive():
            return

        try:
            if not self.url or not self.context:
                raise ValueError("접속 설정을 확인하세요.")

            device_id = self.device_id.get().strip()

            if not device_id or len(device_id) > 128:
                raise ValueError("PC ID를 확인하세요.")

            if not all(
                c.isascii() and (c.isalnum() or c in "-_")
                for c in device_id
            ):
                raise ValueError("잘못된 PC ID입니다.")

            device_uuid = str(UUID(self.device_uuid.get()))
            revision = int(self.revision.get())
            token = self.token.get().strip()

            if revision < 1 or not token or len(token) > 128:
                raise ValueError("등록 정보 또는 토큰을 확인하세요.")

        except ValueError as exc:
            messagebox.showerror("연결 오류", str(exc))
            return

        approved = messagebox.askyesno(
            "화면 공유 승인",
            f"{self.url}\n\n"
            "현재 화면을 관리 PC에 전송하시겠습니까?",
        )

        if not approved:
            return

        self.token.set("")
        self.stop_event.clear()
        self.frame_count.set("0")
        self.status.set("관리 서버 연결 중")
        self.controls(True)

        self.worker = threading.Thread(
            target=self.share,
            args=(device_id, device_uuid, revision, token),
            daemon=True,
        )

        self.worker.start()

    def share(self, device_id, device_uuid, revision, token):
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Device-UUID": device_uuid,
            "X-Device-Revision": str(revision),
            "Content-Type": "image/jpeg",
        }

        count = 0
        result = "화면 공유 중지됨"

        try:
            with httpx.Client(
                verify=self.context,
                timeout=5.0,
                trust_env=False,
                follow_redirects=False,
            ) as client:

                health = client.get(f"{self.url}/health")
                health.raise_for_status()

                if health.json().get("service") != "InstallONE Monitoring":
                    raise RuntimeError("Unexpected server.")

                while not self.stop_event.is_set():
                    data = capture_screen()

                    if self.stop_event.is_set():
                        break

                    if len(data) > 300_000:
                        self.stop_event.wait(2)
                        continue

                    response = client.post(
                        f"{self.url}/frame/{device_id}",
                        headers=headers,
                        content=data,
                    )

                    if response.status_code in (401, 403):
                        result = "연결 권한 만료 또는 해제"
                        break

                    if response.status_code != 200:
                        result = (
                            f"전송 실패: HTTP {response.status_code}"
                        )
                        break

                    count += 1

                    self.root.after(
                        0, self.frame_count.set, str(count)
                    )

                    self.root.after(
                        0, self.status.set, "화면 공유 중"
                    )

                    self.stop_event.wait(2)

        except httpx.HTTPError:
            result = "서버 연결 또는 TLS 인증 오류"

        except Exception as exc:
            result = f"공유 중단: {type(exc).__name__}"

        finally:
            headers.clear()
            token = None

            self.root.after(0, self.finished, result)

    def finished(self, result):
        self.status.set(result)
        self.controls(False)

        if self.closing:
            self.root.destroy()

    def stop(self):
        self.stop_event.set()
        self.status.set("공유 중지 요청 중")

    def close(self):
        self.closing = True

        if self.worker and self.worker.is_alive():
            self.stop()
        else:
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    MonitorAgentGUI(root)
    root.mainloop()