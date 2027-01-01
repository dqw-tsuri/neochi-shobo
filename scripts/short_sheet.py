"""ショートのサムネを、YouTubeのショート欄と同じ切り方で1枚に並べる（ボスに見せる用。手元で作るのでGitHubの時間は使わない）。

見せる:   python3 scripts/short_sheet.py 出力.jpg <回のフォルダ>...
OKが出た: python3 scripts/short_sheet.py --ok <回のフォルダ>...   （short_ok を書く。絵・言葉・位置を変えると無効になる）
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main(a):
    import neochi as N
    from PIL import Image, ImageDraw
    from preflight import short_key
    if a[0] == "--ok":
        for d in a[1:]:
            open(f"{d}/short_ok", "w").write(short_key(d) + "\n")
            print("short_ok:", d)
        return
    out, ds = a[0], a[1:]
    w, h, c = 260, 390, min(6, len(ds))
    S = Image.new("RGB", (c * (w + 10) + 10, -(-len(ds) // c) * (h + 10) + 10), (20, 20, 20))
    with tempfile.TemporaryDirectory() as t:
        for i, d in enumerate(ds):
            ep = json.load(open(f"{d}/episode.json"))
            N.check_short_thumb(ep)
            N.short_thumb(N.owner_file(d, "thumb"), f"{t}/s.png", ep["thumb_catch"], ep.get("series") or f"「{ep['title']}」",
                          length="約2時間", focus=N.short_focus(ep), light=ep.get("thumb_light", False), fixed=ep.get("thumb_size"))
            S.paste(Image.open(f"{t}/s.png").crop((0, 150, 1080, 1770)).resize((w, h)), (10 + i % c * (w + 10), 10 + i // c * (h + 10)))
    S.save(out, quality=90)
    print(out)


if __name__ == "__main__":
    main(sys.argv[1:])
