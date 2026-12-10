#!/bin/bash
# Bấm đúp để chạy: dán link kênh Douyin → ra báo cáo video nào đã bị reup lên YouTube.
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Lần đầu chạy: đang cài thư viện (1-2 phút)..."
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt || { echo "Cài lỗi"; read; exit 1; }
fi
.venv/bin/pip install -q -r requirements.txt -U yt-dlp >/dev/null 2>&1   # cài thư viện còn thiếu + yt-dlp mới nhất
echo ""
read -p "Dán link kênh Douyin: " LINK
read -p "Số video gần nhất cần check [10]: " SO
.venv/bin/python check_trung.py "$LINK" --so-video "${SO:-10}"
echo ""
read -p "Xong. Nhấn Enter để đóng."
