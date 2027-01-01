"""非公開リポジトリで寝落ち書房の GitHub を動かす、ただ1つの入口（2027/1/1 ボス「GitHubの容量を絶対に超えない」「メモじゃなくプログラムに」）。
ここを通さないと、向こうの仕組みは動かない（印がないと 0分で飛ばされる）。通すときに確かめること:
  1) 今月の分数（上限なら止まる） 2) 予約は、3話＋まとめ版が全部できてから1回だけ 3) 全部の回が preflight に合格

python3 scripts/gh_minutes.py                 今月の分数を見るだけ
python3 scripts/gh_minutes.py upload [--dry]  確かめて、予約投稿を動かす（--dry は確かめるだけ）
python3 scripts/gh_minutes.py rethumb|retitle|reschedule|channel-settings|delete [--dry]   先に json を push してから
"""
import datetime as dt
import json
import math
import os
import subprocess
import sys

REPO = "dqw-tsuri/dqw-tsuri-blog"
YT_MAX = 150      # 寝落ち書房が1か月に使ってよい分数
ALL_MAX = 1500    # このリポジトリ全体がここまで来たら、寝落ち書房は動かさない（無料枠は2,000分）


def gh(*a):
    return subprocess.run(["gh", "api", *a], capture_output=True, text=True, check=True).stdout


def count():
    m = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-01T00:00:00Z")
    out = gh("--paginate", f"repos/{REPO}/actions/runs?created=>={m}&per_page=100", "--jq", ".workflow_runs[]|[.id,.path]|@json")
    yt = al = 0
    for i, path in map(json.loads, out.splitlines()):
        jobs = gh(f"repos/{REPO}/actions/runs/{i}/jobs", "--jq", ".jobs[]|select(.conclusion!=\"skipped\")|[.started_at,.completed_at]|@json")
        for a, b in map(json.loads, jobs.splitlines()):
            f = lambda x: dt.datetime.fromisoformat(x.replace("Z", "+00:00"))
            n = max(1, math.ceil(((f(b) if b else dt.datetime.now(dt.timezone.utc)) - f(a)).total_seconds() / 60))
            al += n
            yt += n if ("/yt-" in path or "youtube" in path or "neochi" in path) else 0
    return yt, al


BLOG = os.environ.get("BLOG_DIR", "/home/claude/dqw-tsuri-blog")


def ready():
    """予約に出す回が全部そろっているか。1つでも足りなければ理由を返す。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import neochi as N
    from preflight import check
    root, up = N.ROOT, f"{BLOG}/youtube/neochi/episodes"
    if not os.path.isdir(up):
        return [f"投稿ずみの記録が見えない（{up}）"]
    eps = {n: json.load(open(f"{root}/{n}/episode.json")) for n in sorted(os.listdir(root)) if os.path.exists(f"{root}/{n}/episode.json")}
    wait = [n for n in eps if not os.path.exists(f"{up}/{n}/uploaded.json") and eps[n].get("publish", "") >= "2027-01-04"]
    bad = [] if wait else ["予約を待っている回がない"]
    in_set = {p for n in eps if eps[n].get("kind") == "compile" for p in eps[n].get("parts", [])}
    for n in wait:
        d = f"{root}/{n}"
        if not os.path.exists(f"{d}/done.json"):
            bad.append(f"{n}: まだ動画ができていない（全部そろってから1回で出す）"); continue
        if eps[n].get("kind") != "compile" and n not in in_set:
            bad.append(f"{n}: まとめ版がまだない（3話＋まとめ版を1回で出す）")
        y = json.load(open(f"{d}/done.json")).get("yomi")
        if y and os.path.exists(f"{d}/script.txt") and y != N.script_hash(d):
            bad.append(f"{n}: 動画を作ったあとに読みが変わった")
        bad += [f"{n}: {x}" for x in check(d)[0]]
    return bad


if __name__ == "__main__":
    yt, al = count()
    print(f"今月: 寝落ち書房 {yt}/{YT_MAX}分・このリポジトリ全体 {al}分（ここで止める {ALL_MAX}・無料枠 2000）")
    if len(sys.argv) > 1:
        what = sys.argv[1]
        flow = {"upload": "youtube-upload", **{k: f"yt-{k}" for k in ("rethumb", "retitle", "reschedule", "channel-settings", "delete")}}[what]
        if yt + 15 > YT_MAX or al + 15 > ALL_MAX:
            sys.exit("枠を超えるおそれがあるので動かさない")
        if what == "upload":
            bad = ready()
            if bad:
                sys.exit("まだ出さない:\n  " + "\n  ".join(bad))
        if "--dry" in sys.argv:
            print("確かめただけ（動かしていない）"); sys.exit()
        gh("-X", "POST", f"repos/{REPO}/actions/workflows/{flow}.yml/dispatches", "-f", "ref=main",
           "-f", f"inputs[ok]=checked-{dt.datetime.now():%Y%m%d%H%M}")
        print(what, "を動かした")
