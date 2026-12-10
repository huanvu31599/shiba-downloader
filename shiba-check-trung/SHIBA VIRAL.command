#!/bin/bash
# Bấm đúp: mở trang điều khiển Shiba Viral trên trình duyệt (http://127.0.0.1:8765).
# Để nguyên cửa sổ Terminal này trong lúc dùng. Đóng cửa sổ = tắt.
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Lần đầu chạy: đang cài thư viện (1-2 phút)..."
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt || { echo "Cài lỗi"; read; exit 1; }
fi
.venv/bin/pip install -q -r requirements.txt -U yt-dlp >/dev/null 2>&1
# đã có trang đang chạy thì chỉ mở lại trình duyệt
if curl -s -o /dev/null http://127.0.0.1:8765/api/trangthai; then
  open http://127.0.0.1:8765; exit 0
fi
.venv/bin/python app.py
