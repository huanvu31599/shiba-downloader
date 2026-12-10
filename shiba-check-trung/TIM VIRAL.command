#!/bin/bash
# Bấm đúp: quét Douyin (kênh theo dõi trong Shiba Downloader) + YouTube VN → báo cáo video viral & từ khoá đang lên.
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Lần đầu chạy: đang cài thư viện (1-2 phút)..."
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt || { echo "Cài lỗi"; read; exit 1; }
fi
.venv/bin/pip install -q -U yt-dlp >/dev/null 2>&1
.venv/bin/python viral.py "$@"
echo ""
read -p "Xong. Nhấn Enter để đóng."
