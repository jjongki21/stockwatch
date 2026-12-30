"""와이프 PC용 배포 폴더: 파이썬 + 필요한 패키지 + 앱. 키·계좌 파일은 넣지 않음"""
import importlib.metadata as md
import json
import shutil
import sys
from pathlib import Path

from packaging.requirements import Requirement

SRC = Path(__file__).resolve().parent.parent
OUT = SRC / 'dist' / 'StockWatch'
PY = Path(sys.base_prefix)
skip = shutil.ignore_patterns('__pycache__', '*.pyc')

assert not OUT.exists(), OUT
rt = OUT / 'python'
rt.mkdir(parents=True)
for f in PY.iterdir():
    if f.is_file() and (f.suffix in ('.exe', '.dll') or f.name == 'LICENSE.txt'):
        shutil.copy2(f, rt / f.name)
shutil.copytree(PY / 'DLLs', rt / 'DLLs', ignore=skip)
shutil.copytree(PY / 'Lib', rt / 'Lib', ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'site-packages', 'test', 'idlelib', 'tkinter', 'turtledemo'))

# 필요한 패키지와 그 하위 의존성만
seen, todo = {}, ['flask', 'pandas', 'requests', 'yfinance', 'tzdata']
while todo:
    name = todo.pop()
    key = name.lower().replace('_', '-')
    if key in seen:
        continue
    dist = md.distribution(name)
    seen[key] = dist
    for r in dist.requires or []:
        r = Requirement(r)
        if r.marker is None or r.marker.evaluate({'extra': ''}):
            todo.append(r.name)
site = rt / 'Lib' / 'site-packages'
for dist in seen.values():
    for f in dist.files or []:
        if '..' in f.parts or '__pycache__' in f.parts:
            continue
        src = Path(dist.locate_file(f))
        if src.is_file():
            dst = site / Path(*f.parts)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

for f in SRC.glob('*.py'):
    shutil.copy2(f, OUT / f.name)
shutil.copytree(SRC / 'static', OUT / 'static')
sf = SRC / 'settings.json'  # 저장소에는 없는 파일이라 없으면 기본값
settings = json.loads(sf.read_text(encoding='utf-8')) if sf.exists() else {}
(OUT / 'settings.json').write_text(json.dumps(settings), encoding='utf-8')

(OUT / '.env').write_text(
    '# 토스증권 Open API 키를 = 뒤에 붙여넣고 저장하세요 (이 파일은 남에게 보내지 마세요)\n'
    'TOSS_CLIENT_ID=\n'
    'TOSS_CLIENT_SECRET=\n'
    '# 알림이 오면 Windows 팝업도 띄우기\n'
    'STOCKWATCH_PC_POPUP=1\n', encoding='utf-8')

START = r'''@echo off
cd /d "%~dp0"
if not defined PORT set PORT=5000
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if %errorlevel%==0 goto open
if defined SW_TEST goto run
findstr /r /c:"^TOSS_CLIENT_ID=." .env >nul 2>nul
if errorlevel 1 (
  echo Enter the Toss API key in Notepad, save, and close Notepad.
  notepad .env
)
:run
echo Starting StockWatch... first start can take a minute.
powershell -NoProfile -Command "Start-Process -FilePath 'python\python.exe' -ArgumentList '-E','-s','-X','utf8','app.py' -WorkingDirectory (Get-Location).Path -WindowStyle Hidden -RedirectStandardOutput 'server.log' -RedirectStandardError 'server.err.log'"
powershell -NoProfile -Command "for($i=0;$i -lt 90;$i++){ if(Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue){exit 0}; Start-Sleep 1 }; exit 1"
if errorlevel 1 (
  echo Failed to start. Send the file server.err.log to your family helper.
  if not defined SW_TEST pause
  exit /b 1
)
:open
rem Start automatically when this PC is turned on (turn off with the autostart-off file)
if not exist autostart.off (
  set "SW_SELF=%~f0"
  powershell -NoProfile -Command "$d=$env:SW_STARTUP; if(-not $d){$d=[Environment]::GetFolderPath('Startup')}; $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'StockWatch.lnk')); $s.TargetPath=$env:SW_SELF; $s.WorkingDirectory=(Split-Path $env:SW_SELF); $s.WindowStyle=7; $s.Save()"
)
if not defined SW_TEST start "" http://localhost:%PORT%
'''
STOP = (SRC / 'Stop-StockWatch.bat').read_text(encoding='utf-8')
AUTO_OFF = r'''@echo off
cd /d "%~dp0"
echo off> autostart.off
powershell -NoProfile -Command "$d=$env:SW_STARTUP; if(-not $d){$d=[Environment]::GetFolderPath('Startup')}; Remove-Item (Join-Path $d 'StockWatch.lnk') -ErrorAction SilentlyContinue"
echo Auto start is OFF. Run the start file again after deleting autostart.off to turn it on.
if not defined SW_TEST timeout /t 4 >nul
'''
AUTO_ON = r'''@echo off
cd /d "%~dp0"
del autostart.off >nul 2>nul
for %%F in ("StockWatch *.bat") do findstr /c:":open" "%%~fF" >nul && call "%%~fF"
echo Auto start is ON.
if not defined SW_TEST timeout /t 4 >nul
'''
UPDATE = r'''@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File update.ps1
if errorlevel 1 (
  if not defined SW_TEST pause
  exit /b 1
)
for %%F in ("StockWatch *.bat") do findstr /c:":open" "%%~fF" >nul && call "%%~fF"
'''
shutil.copy2(SRC / 'tools' / 'update.ps1', OUT / 'update.ps1')

for name, text in (('StockWatch 시작.bat', START), ('StockWatch 종료.bat', STOP), ('StockWatch 업데이트.bat', UPDATE),
                   ('자동시작 끄기.bat', AUTO_OFF), ('자동시작 켜기.bat', AUTO_ON)):
    (OUT / name).write_text(text.replace('\r\n', '\n'), encoding='ascii', newline='\r\n')

(OUT / '처음 설치 안내.txt').write_text('''StockWatch 사용 방법

[처음 한 번]
1. 압축을 풉니다. (압축 파일 안에서 바로 실행하면 안 됩니다)
2. 토스증권에서 Open API 키를 발급받고, 허용 IP를 등록합니다.
3. 'StockWatch 시작.bat' 을 더블클릭합니다.
   - "Windows의 PC 보호" 창이 뜨면 [추가 정보] → [실행]
   - 메모장이 열리면 TOSS_CLIENT_ID= 와 TOSS_CLIENT_SECRET= 뒤에 키를 붙여넣고 저장한 뒤 메모장을 닫습니다.
4. 인터넷 브라우저가 열리면 끝입니다. 알림 소리를 들으려면 화면을 한 번 클릭해 두세요.

[매일]
- 'StockWatch 시작.bat' 더블클릭. 화면 주소는 http://localhost:5000
- 그만 쓸 때는 'StockWatch 종료.bat'
- 알림은 PC가 켜져 있고 StockWatch가 실행 중일 때만 옵니다.
- 한 번 실행하면 다음부터는 PC를 켜고 로그인할 때 자동으로 시작됩니다. 원하지 않으면 '자동시작 끄기.bat'.
- 새 버전이 나오면 'StockWatch 업데이트.bat' 을 더블클릭합니다. 키와 설정, 기록은 그대로 남습니다.
- 손절·익절 알림 외에, 보유 기간 마지막 날에는 장 마감 30분 전에 알림이 옵니다.

[오래 켜 둘 때]
- StockWatch가 켜져 있는 동안에는 PC가 절전에 들어가지 않습니다. 노트북 덮개를 닫거나 직접 절전을 누르면 알림이 멈춥니다.
- 화면 아래에 주황색 띠가 뜨면 그 안의 안내대로 해 주세요.
- 크롬을 쓰면 설정 > 성능 > '항상 활성 상태로 유지할 사이트'에 localhost를 추가해 주세요.

[안 될 때]
- 계좌가 안 보이고 "IP address not allowed"가 나오면 토스에 지금 IP를 다시 등록합니다.
''', encoding='utf-8-sig', newline='\r\n')
print('packages', len(seen), 'site-packages ok')
