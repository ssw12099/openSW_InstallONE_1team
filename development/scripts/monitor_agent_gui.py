import base64
import json
import queue
import re
import ssl
import sys
import threading
import tkinter as tk

from pathlib import Path
from tkinter import ttk, messagebox

import httpx

from monitor_agent import server_url
from monitor_capture import capture_screen

from installone.monitor_device import load_device_uuid
from installone.monitor_identity import (
    load_identity,
    sign_challenge,
)


def application_folder():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent

    return Path(__file__).resolve().parent


def load_config(folder):
    folder = Path(folder)

    data = json.loads(
        (folder / "monitor-config.json").read_text(
            encoding="utf-8-sig"
        )
    )

    if data.get("server_port") != 8766:
        raise ValueError("Invalid server port.")

    if data.get("certificate") != "monitor-cert.pem":
        raise ValueError("Invalid certificate.")

    url = server_url(data["server_host"])

    context = ssl.create_default_context(
        cafile=str(folder / "monitor-cert.pem")
    )

    return url, context


def authenticate(client, url, device_uuid, identity):
    endpoint = f"{url}/pairing/{device_uuid}"

    response = client.get(endpoint)

    if response.status_code == 404:
        return None

    response.raise_for_status()

    challenge = response.json()

    device_id = challenge["device_id"]
    revision = challenge["revision"]

    if challenge["device_uuid"] != device_uuid:
        raise ValueError("Device UUID mismatch.")

    if not isinstance(device_id, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,128}", device_id
    ):
        raise ValueError("Invalid device ID.")

    if type(revision) is not int or revision < 1:
        raise ValueError("Invalid revision.")

    payload = base64.b64decode(
        challenge["payload"], validate=True
    )

    prefix = (
        f"InstallONE-Monitor-v1|"
        f"{device_id}|{device_uuid}|{revision}|"
    ).encode("ascii")

    if not payload.startswith(prefix):
        raise ValueError("Invalid challenge.")

    nonce = payload[len(prefix):]

    if not re.fullmatch(rb"[0-9a-f]{64}", nonce):
        raise ValueError("Invalid challenge nonce.")

    signature = sign_challenge(identity, payload)

    response = client.post(
        endpoint,
        json={
            "approved": True,
            "signature": signature,
        },
    )

    response.raise_for_status()

    result = response.json()

    if (
        result.get("device_id") != device_id
        or result.get("device_uuid") != device_uuid
        or result.get("revision") != revision
    ):
        raise ValueError("Authentication mismatch.")

    token = result.get("token")

    if not isinstance(token, str) or not 1 <= len(token) <= 128:
        raise ValueError("Invalid session token.")

    return {
        "device_id": device_id,
        "device_uuid": device_uuid,
        "revision": revision,
        "token": token,
    }


class MonitorAgentGUI:

    def __init__(self, root):
        self.root = root
        self.folder = application_folder()

        self.url, self.context = load_config(self.folder)

        self.device_uuid = load_device_uuid(self.folder)

        self.identity = load_identity(
            self.folder / "identity"
        )

        self.messages = queue.Queue()
        self.stop_event = threading.Event()
        self.worker = None
        self.closing = False

        root.title("InstallONE 화면 공유")
        root.geometry("540x360")
        root.resizable(False, False)

        self.status = tk.StringVar(
            value="화면 공유 대기 중"
        )

        self.frame_count = tk.StringVar(value="0")

        frame = ttk.Frame(root, padding=24)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text="InstallONE 화면 공유",
            font=("맑은 고딕", 18, "bold"),
        ).pack(anchor="w", pady=(0, 16))

        ttk.Label(
            frame,
            text=f"관리 서버: {self.url}",
        ).pack(anchor="w", pady=4)

        ttk.Label(
            frame,
            text="장치 인증: 자동 설정 완료",
        ).pack(anchor="w", pady=4)

        ttk.Separator(frame).pack(
            fill="x", pady=14
        )

        ttk.Label(
            frame,
            textvariable=self.status,
            wraplength=470,
        ).pack(anchor="w", pady=6)

        ttk.Label(
            frame,
            textvariable=self.frame_count,
        ).pack(anchor="w")

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=18)

        self.start_button = ttk.Button(
            buttons,
            text="화면 공유 시작",
            command=self.start,
        )
        self.start_button.pack(
            side="left", expand=True, fill="x", padx=4
        )

        self.stop_button = ttk.Button(
            buttons,
            text="공유 중지",
            command=self.stop,
            state="disabled",
        )
        self.stop_button.pack(
            side="left", expand=True, fill="x", padx=4
        )

        ttk.Label(
            frame,
            text="화면은 승인 후에만 전송되며 녹화하지 않습니다.",
            wraplength=470,
        ).pack(anchor="w")

        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll_messages)

    def start(self):
        if self.worker and self.worker.is_alive():
            return

        approved = messagebox.askyesno(
            "화면 공유 승인",
            "관리 서버에 현재 화면을 공유하시겠습니까?\n\n"
            f"서버: {self.url}\n\n"
            "공유 중지 버튼으로 언제든 종료할 수 있습니다.",
            parent=self.root,
        )

        if not approved:
            return

        self.stop_event.clear()

        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")

        self.status.set("관리자 인증 요청 대기 중")
        self.frame_count.set("전송 화면: 0장")

        self.worker = threading.Thread(
            target=self.share,
            daemon=True,
        )

        self.worker.start()

    def share(self):
        headers = {}
        session = None
        count = 0

        try:
            with httpx.Client(
                verify=self.context,
                timeout=5.0,
                trust_env=False,
                follow_redirects=False,
            ) as client:

                while not self.stop_event.is_set():
                    session = authenticate(
                        client,
                        self.url,
                        self.device_uuid,
                        self.identity,
                    )

                    if session is not None:
                        break

                    self.stop_event.wait(2)

                if self.stop_event.is_set():
                    return

                headers = {
                    "Authorization": (
                        f"Bearer {session['token']}"
                    ),
                    "X-Device-UUID": self.device_uuid,
                    "X-Device-Revision": str(
                        session["revision"]
                    ),
                    "Content-Type": "image/jpeg",
                }

                endpoint = (
                    f"{self.url}/frame/"
                    f"{session['device_id']}"
                )

                self.messages.put((
                    "status",
                    "화면 공유 중",
                ))

                while not self.stop_event.is_set():
                    image = capture_screen()

                    if self.stop_event.is_set():
                        break

                    if len(image) > 300000:
                        raise ValueError(
                            "Frame exceeds size limit."
                        )

                    response = client.post(
                        endpoint,
                        content=image,
                        headers=headers,
                    )

                    if response.status_code in (401, 403):
                        self.messages.put((
                            "status",
                            "관리자에 의해 공유가 종료되었습니다.",
                        ))
                        break

                    response.raise_for_status()

                    count += 1

                    self.messages.put((
                        "count",
                        f"전송 화면: {count}장",
                    ))

                    self.stop_event.wait(2)

        except httpx.HTTPStatusError as exc:
            self.messages.put((
                "status",
                f"서버 요청 실패: {exc.response.status_code}",
            ))

        except httpx.RequestError:
            self.messages.put((
                "status",
                "관리 서버 연결 또는 인증서 확인 실패",
            ))

        except Exception:
            self.messages.put((
                "status",
                "장치 인증 또는 화면 공유 실패",
            ))

        finally:
            if session is not None:
                try:
                    stop_headers = {
                        "Authorization": (
                            f"Bearer {session['token']}"
                        ),
                        "X-Device-UUID": self.device_uuid,
                        "X-Device-Revision": str(
                            session["revision"]
                        ),
                    }

                    with httpx.Client(
                        verify=self.context,
                        timeout=3.0,
                        trust_env=False,
                        follow_redirects=False,
                    ) as stop_client:
                        stop_client.post(
                            f"{self.url}/session/"
                            f"{session['device_id']}/stop",
                            headers=stop_headers,
                        )

                    stop_headers.clear()

                except httpx.HTTPError:
                    pass

            headers.clear()

            if session is not None:
                session.clear()

            self.messages.put(("finished", None))

    def stop(self):
        self.stop_event.set()
        self.status.set("화면 공유 중지 중")
        self.stop_button.configure(state="disabled")

    def poll_messages(self):
        try:
            while True:
                kind, value = self.messages.get_nowait()

                if kind == "status":
                    self.status.set(value)

                elif kind == "count":
                    self.frame_count.set(value)

                elif kind == "finished":
                    if self.stop_event.is_set():
                        self.status.set("화면 공유 중지됨")

                    self.start_button.configure(
                        state="normal"
                    )
                    self.stop_button.configure(
                        state="disabled"
                    )

        except queue.Empty:
            pass

        if self.closing:
            if not self.worker or not self.worker.is_alive():
                self.root.destroy()
                return

        self.root.after(100, self.poll_messages)

    def close(self):
        self.closing = True
        self.stop_event.set()

        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="disabled")


def main():
    root = tk.Tk()

    try:
        MonitorAgentGUI(root)
    except Exception:
        root.withdraw()

        messagebox.showerror(
            "InstallONE",
            "장치 설정을 불러올 수 없습니다.\n"
            "PC 준비 및 장치 등록 상태를 확인하세요.",
            parent=root,
        )

        root.destroy()
        return

    root.mainloop()


if __name__ == "__main__":
    main()