#!/bin/bash
# Bấm đúp: tự tìm video đang nổ trên Douyin (≤3 phút, 30 ngày, top thịnh hành + từ khoá) rồi check YouTube VN.
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Lần đầu chạy: đang cài thư viện (1-2 phút)..."
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt || { echo "Cài lỗi"; read; exit 1; }
fi
.venv/bin/pip install -q -r requirements.txt -U yt-dlp >/dev/null 2>&1   # cài thư viện còn thiếu + yt-dlp mới nhất
.venv/bin/python douyin.py "$@"
echo ""
read -p "Xong. Nhấn Enter để đóng."
