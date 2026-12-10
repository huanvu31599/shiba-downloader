#!/bin/bash
# Bấm đúp: đưa thư mục này lên GitHub (repo RIÊNG TƯ shiba-check-trung) rồi mở link.
cd "$(dirname "$0")"
if ! command -v gh >/dev/null 2>&1; then
  echo "Máy chưa có GitHub CLI. Cài bằng:  brew install gh   rồi chạy lại file này."
  read -p "Nhấn Enter để đóng."; exit 1
fi
gh auth status >/dev/null 2>&1 || gh auth login --web --git-protocol https
[ -d .git ] || git init -q -b main
git add -A
git commit -q -m "Cập nhật Shiba Check Trùng + Shiba Viral" 2>/dev/null
if git remote get-url origin >/dev/null 2>&1; then
  git push -u origin main
else
  gh repo create shiba-check-trung --private --source . --push
fi
URL=$(gh repo view --json url -q .url)
echo ""; echo "Link: $URL"; open "$URL"
read -p "Xong. Nhấn Enter để đóng."
