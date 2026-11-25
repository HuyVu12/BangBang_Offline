"""Play with friends: the portable server plus a Cloudflare quick tunnel.

Started by Choi_Cung_Ban_Be.bat with the bundled interpreter. The game needs
HTTPS (Web Crypto), so friends join through https://<random>.trycloudflare.com
while the server itself stays on 127.0.0.1. New accounts require an invite
code kept in data/registration_code.txt (never committed). Extra arguments
are passed to portable_launcher unchanged.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque

ROOT = Path(__file__).resolve().parents[1]
CODE_FILE = ROOT / 'data' / 'registration_code.txt'
TUNNEL_URL = re.compile(r'https://[a-z0-9-]+\.trycloudflare\.com')


def find_cloudflared():
    candidates = [shutil.which('cloudflared'),
                  os.path.expandvars(r'%ProgramFiles(x86)%\cloudflared\cloudflared.exe'),
                  os.path.expandvars(r'%ProgramFiles%\cloudflared\cloudflared.exe'),
                  os.path.expandvars(r'%LOCALAPPDATA%\Microsoft\WinGet\Links\cloudflared.exe')]
    return next((c for c in candidates if c and Path(c).is_file()), None)


def registration_code():
    code = os.environ.get('BB_REGISTRATION_CODE', '').strip()
    if code:
        return code
    if CODE_FILE.is_file():
        code = CODE_FILE.read_text(encoding='utf-8').strip()
        if code:
            return code
    print('Chưa có mã đăng ký. Bạn bè cần mã này để tạo tài khoản mới.', flush=True)
    while True:
        code = input('Đặt mã đăng ký (ít nhất 6 ký tự): ').strip()
        if len(code) >= 6:
            break
        print('Mã quá ngắn.')
    CODE_FILE.write_text(code + '\n', encoding='utf-8')
    print('Đã lưu mã vào', CODE_FILE, '(sửa file này để đổi mã).', flush=True)
    return code


def state_dir(argv):
    if '--state-dir' in argv:
        i = argv.index('--state-dir')
        if i + 1 < len(argv):
            return Path(argv[i + 1]).resolve()
    return ROOT / 'runtime' / 'state'


def banner(url, code):
    line = '=' * 64
    print(f'\n{line}\n  GỬI CHO BẠN BÈ:\n    Link:         {url}/html5/\n    Mã đăng ký:   {code}\n'
          f'  (Link đổi mỗi lần chạy. Tài khoản cũ đăng nhập bình thường.)\n{line}\n', flush=True)


def run_tunnel(exe, ready_file, started, code, stop, holder):
    """Wait for this run's server, then keep a quick tunnel to it (with retries)."""
    url = None
    while not stop.is_set():
        try:
            if ready_file.stat().st_mtime >= started:
                url = json.loads(ready_file.read_text(encoding='utf-8'))['url']
                break
        except (OSError, ValueError, KeyError):
            pass
        stop.wait(0.5)
    failures = 0
    while url and not stop.is_set():
        # IPv4 + HTTP/2 over TCP: home networks often break IPv6 or block QUIC.
        proc = subprocess.Popen([exe, 'tunnel', '--no-autoupdate', '--edge-ip-version', '4',
                                 '--protocol', 'http2', '--url', url],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                text=True, encoding='utf-8', errors='replace')
        holder[:] = [proc]
        shown, errors = False, deque(maxlen=4)
        for line in proc.stderr:  # cloudflared logs to stderr; keep draining it
            if ' ERR ' in line:
                errors.append(line.strip())
            match = TUNNEL_URL.search(line)
            if match and not shown:
                shown = True
                failures = 0
                banner(match.group(0), code)
        if stop.is_set():
            return
        failures += 1
        print('Tunnel Cloudflare bị ngắt.', *(f'  {e}' for e in errors), sep=os.linesep, flush=True)
        if failures >= 5:
            print('Không mở lại được tunnel sau 5 lần. Kiểm tra mạng rồi chạy lại file BAT.', flush=True)
            return
        delay = 5 * failures
        print(f'Thử lại sau {delay} giây (link mới sẽ hiện ở trên).', flush=True)
        stop.wait(delay)


def main():
    exe = find_cloudflared()
    if not exe:
        print('Chưa cài cloudflared. Mở cmd và chạy:\n'
              '  winget install --id Cloudflare.cloudflared -e\n'
              'rồi mở lại Choi_Cung_Ban_Be.bat.', file=sys.stderr)
        return 1
    code = registration_code()
    os.environ['BB_REGISTRATION_CODE'] = code
    # The tunnel connects from this machine: trust its X-Forwarded-Proto only.
    os.environ['BB_TRUSTED_PROXIES'] = '127.0.0.1/32,::1/128'
    passthrough = sys.argv[1:]
    stop, holder = threading.Event(), []
    started = time.time() - 1
    tunnel = threading.Thread(target=run_tunnel, daemon=True,
                              args=(exe, state_dir(passthrough) / 'ready.json', started, code, stop, holder))
    tunnel.start()
    sys.path.insert(0, str(ROOT / 'server'))
    import portable_launcher
    sys.argv = [str(ROOT / 'server' / 'portable_launcher.py'), *passthrough]
    try:
        return portable_launcher.main()
    except KeyboardInterrupt:
        print('\nĐã dừng server.')
        return 0
    except Exception as exc:
        print('\nKHÔNG KHỞI ĐỘNG ĐƯỢC:', exc, file=sys.stderr)
        return 1
    finally:
        stop.set()
        for proc in holder:
            proc.terminate()


if __name__ == '__main__':
    raise SystemExit(main())
