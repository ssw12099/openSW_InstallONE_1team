"""InstallONE monitoring screen capture prototype."""

from io import BytesIO

import mss
from PIL import Image


MAX_WIDTH = 1280
MAX_HEIGHT = 720
JPEG_QUALITY = 65


def capture_screen() -> bytes:
    """Capture the primary display and return JPEG bytes."""

    with mss.MSS() as sct:
        monitor = sct.monitors[1]
        screenshot = sct.grab(monitor)

        image = Image.frombytes(
            "RGB",
            screenshot.size,
            screenshot.rgb,
        )

        image.thumbnail(
            (MAX_WIDTH, MAX_HEIGHT),
            Image.Resampling.LANCZOS,
        )

        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=JPEG_QUALITY,
            optimize=True,
        )

        return output.getvalue()


def main():
    print("InstallONE 화면 캡처 테스트")
    print("현재 PC의 기본 모니터를 1회 캡처합니다.")
    print("외부 전송 및 파일 저장은 하지 않습니다.")

    answer = input("화면 캡처를 허용하시겠습니까? (y/n): ")

    if answer.strip().lower() != "y":
        print("화면 캡처를 취소했습니다.")
        return

    try:
        data = capture_screen()

        with Image.open(BytesIO(data)) as image:
            print("\n[화면 캡처 성공]")
            print(f"이미지 형식: {image.format}")
            print(f"해상도: {image.width} x {image.height}")
            print(f"이미지 크기: {len(data):,} bytes")

    except Exception as exc:
        print(f"화면 캡처 실패: {exc}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()