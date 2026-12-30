"""경고 알림: 콘솔 + (선택) 텔레그램 + (Windows) 토스트."""
import os
import subprocess
import requests


def _telegram(text: str) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": text},
            timeout=10,
        )
    except requests.RequestException as e:
        print(f"[텔레그램 전송 실패] {e}")


def _windows_toast(title: str, text: str) -> None:
    if os.name != "nt":
        return
    t, m = title.replace("'", ""), text.replace("'", "").replace("\n", " ")
    ps = (
        "[void][Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime];"
        "$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent('ToastText02');"
        f"$x.GetElementsByTagName('text')[0].AppendChild($x.CreateTextNode('{t}'))|Out-Null;"
        f"$x.GetElementsByTagName('text')[1].AppendChild($x.CreateTextNode('{m}'))|Out-Null;"
        "$n=[Windows.UI.Notifications.ToastNotification]::new($x);"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('StockWatch').Show($n)"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, timeout=10)
    except Exception:
        pass


SOUND = False  # 서버 PC 스피커 알림음. 설정 pc_sound 를 켠 경우에만 울림


def _sound() -> None:
    """PC 스피커로 알림음 (서버가 켜져 있으면 웹 페이지를 닫아도 울림)."""
    if os.name != "nt" or not SOUND:
        return
    def play():
        try:
            import winsound
            for f, ms in ((880, 160), (1175, 160), (1480, 260)):
                winsound.Beep(f, ms)
        except Exception:
            pass
    import threading
    threading.Thread(target=play, daemon=True).start()


def send_alert(title: str, text: str) -> None:
    print(f"\n🔔 {title}\n{text}\n")
    _telegram(f"{title}\n{text}")
    if os.getenv("STOCKWATCH_PC_POPUP") == "1":  # 서버 PC 팝업은 기본 끔 (알림은 접속한 PC 화면에서 봄)
        _windows_toast(title, text)
    _sound()
