"""Shiba Tìm YouTube — theo dõi kênh YouTube Việt Nam, tìm video đang lên và từ khoá đang lên.

Chạy:  python3 youtube.py [--ngay 14]

Nguồn: kenh_moi.txt + kênh đối thủ mà Check trùng / Tìm Douyin đã tự tìm ra.
  Có youtube_key.txt (YouTube Data API key) thì có ngày đăng chính xác; không có thì dùng yt-dlp.
Chấm điểm:
  Vượt trội (x) = view ÷ view trung vị của chính kênh (Shorts so với Shorts, video dài so với video dài).
  Tốc độ = view/giờ từ lúc đăng, và view tăng thêm/giờ từ lần quét trước.
Từ khoá đang lên được lưu lại để TIM DOUYIN tự dùng làm từ khoá tìm Douyin.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime

import check_trung as ct
import viral as vr

log = ct.log


def bao_cao(yt: list[dict], kw: list[dict], ngay: int) -> "vr.Path":
    e = ct.html.escape

    def rows(ds):
        out = []
        for v in ds:
            url = f"https://www.youtube.com/{'shorts/' if v['is_short'] else 'watch?v='}{v['id']}"
            moi = f' · gần đây +{ct._so(v["toc_do_moi"])}/giờ' if v.get("toc_do_moi") else ""
            tuoi = vr._gio_txt(v["tuoi_gio"]) + (" trước" if v["co_ngay_dang"] else " (từ lần quét đầu)")
            out.append(
                f'<tr><td><a href="{url}" target="_blank"><img src="https://i.ytimg.com/vi/{v["id"]}/mqdefault.jpg"></a></td>'
                f'<td><b>{e(v["channel"])}</b><br><a href="{url}" target="_blank">{e(v["title"][:110])}</a><br>'
                f'<small>{ct._so(v["views"])} view · trung vị kênh {ct._so(v["median"])} · {tuoi} · '
                f'{ct._so(v["toc_do"])} view/giờ{moi} · {"Shorts" if v["is_short"] else vr._dur(v["duration"])}</small></td>'
                f'<div class="nut"><a class="btn" href="{url}" target="_blank">▶ Xem video</a></div></td>'
                f'<td class="x">{vr._lua(v["x"])} x{v["x"]}</td></tr>')
        return "".join(out) or "<tr><td>Chưa có</td></tr>"

    moi = [v for v in yt if v["tuoi_gio"] <= ngay * 24]
    top = sorted([v for v in moi if v["x"] >= 2], key=lambda v: -v["x"])[:40]
    nhanh = sorted(moi, key=lambda v: -(v.get("toc_do_moi") or v["toc_do"]))[:20]
    kwh = "".join(
        f'<tr><td><b>{e(k["tu"])}</b><br><small>{k["so_hot"]} video hot / {k["so_tong"]} video</small></td><td><small>'
        + "<br>".join(f'<a href="https://www.youtube.com/watch?v={x["id"]}" target="_blank">{e(x["title"][:80])}</a> ({ct._so(x["views"])})'
                      for x in k["vi_du"]) + "</small></td></tr>" for k in kw) or "<tr><td>Chưa đủ dữ liệu (cần quét vài lần)</td></tr>"
    body = (f'<div class="box"><h2>Vượt trội nhất ({ngay} ngày)</h2><table>{rows(top)}</table></div>'
            f'<div class="box"><h2>Tăng nhanh nhất</h2><table>{rows(nhanh)}</table></div>') if yt else \
        '<div class="box">Chưa có kênh: thêm link kênh YouTube VN vào kenh_moi.txt.</div>'
    page = f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Tìm YouTube {datetime.now():%d/%m}</title>{vr.CSS}
<header class="top"><h1>📺 YouTube VN đang lên</h1><small>{datetime.now():%H:%M %d/%m/%Y} · {len({v["channel"] for v in yt})} kênh · {len(yt)} video đã quét</small></header>
{body}<div class="box"><h2>Từ khoá đang lên (7 ngày)</h2><small>TIM DOUYIN sẽ tự dùng các từ khoá này để tìm trên Douyin.</small>
<table>{kwh}</table></div>"""
    ct.OUT.mkdir(exist_ok=True)
    path = ct.OUT / f"youtube_{datetime.now():%Y%m%d_%H%M}.html"
    path.write_text(page, encoding="utf-8")
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description="Tìm video và từ khoá đang lên trên YouTube VN")
    ap.add_argument("--ngay", type=int, default=14, help="chỉ xét video đăng trong N ngày")
    a = ap.parse_args()
    try:
        con = vr.vdb()
        yt = vr.quet_youtube(con, a.ngay)
        kw = vr.tu_khoa(con)
        path = bao_cao(yt, kw, a.ngay)
        vr.luu_json("youtube_moi_nhat.json", {
            "luc": int(vr.NOW), "ngay": a.ngay, "bao_cao": path.name, "loi": list(dict.fromkeys(ct.LOI)),
            "videos": [{k: v.get(k) for k in ("id", "title", "channel", "views", "median", "x", "tuoi_gio", "co_ngay_dang",
                                              "toc_do", "toc_do_moi", "is_short", "duration")} for v in yt],
            "tu_khoa": [{"tu": k["tu"], "so_hot": k["so_hot"], "so_tong": k["so_tong"], "vi_du": k["vi_du"]} for k in kw]})
        log("")
        for v in sorted([v for v in yt if v["tuoi_gio"] <= a.ngay * 24], key=lambda v: -v["x"])[:10]:
            log(f"  x{v['x']:<6} {v['channel'][:16]:16} {v['title'][:44]}")
        for k in kw[:10]:
            log(f"  từ khoá: {k['tu']}  ({k['so_hot']} video hot)")
        log(f"\nBáo cáo: {path}")
        vr.mo_file(path)
    except Exception as e:
        log(f"\n✗ Lỗi: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
