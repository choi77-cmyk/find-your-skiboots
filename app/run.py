import uvicorn
import qrcode
from pycloudflared import try_cloudflare


def print_terminal_qr(url: str) -> None:
    """주어진 URL을 터미널 콘솔에 스캔 가능한 텍스트 QR코드로 출력합니다."""
    qr = qrcode.QRCode(border=2)
    qr.add_data(url)
    qr.make(fit=True)
    # invert=True 옵션을 주면 어두운 터미널 배경에서도 스마트폰 카메라가 잘 인식합니다
    qr.print_ascii(invert=True)


if __name__ == "__main__":
    PORT = 8000

    # 1. 외부 접속 터널 URL 생성
    tunnel_info = try_cloudflare(port=PORT)
    mobile_url = tunnel_info.tunnel

    print("\n" + "=" * 60)
    print("🚀 FIND_YOUR_SKIBOOTS 서버가 시작되었습니다!")
    print(f"💻 내 PC 접속 주소   : http://127.0.0.1:{PORT}")
    print(f"📱 스마트폰 접속 주소: {mobile_url}")
    print("📷 아래 QR코드를 스마트폰 카메라로 스캔하세요:")
    print("=" * 60)

    # 2. 터미널에 QR코드 출력
    print_terminal_qr(mobile_url)
    print("=" * 60 + "\n")

    # 3. FastAPI 서버 실행
    uvicorn.run("app.main:app", host="0.0.0.0", port=PORT, reload=False)
