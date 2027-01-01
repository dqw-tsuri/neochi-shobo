"""非公開リポジトリで GitHub を動かす前に必ず通す（2027/1/1 ボス「GitHubの容量を絶対に超えない」）。
今月の使用分数（1つの仕事ごとに切り上げ）を数えて、上限なら止まる。手元で動くので、数えるのに枠は使わない。

python3 scripts/gh_minutes.py                 今月の分数を見るだけ
python3 scripts/gh_minutes.py upload          数えて、大丈夫なら予約投稿を動かす
python3 scripts/gh_minutes.py check           数えて、大丈夫なら終わり（サムネ差し替えなど、push で動くものの前に）
"""
import datetime as dt
import json
import math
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


if __name__ == "__main__":
    yt, al = count()
    print(f"今月: 寝落ち書房 {yt}/{YT_MAX}分・このリポジトリ全体 {al}分（ここで止める {ALL_MAX}・無料枠 2000）")
    if len(sys.argv) > 1:
        if yt + 15 > YT_MAX or al + 15 > ALL_MAX:
            sys.exit("枠を超えるおそれがあるので動かさない")
        if sys.argv[1] == "upload":
            gh("-X", "POST", f"repos/{REPO}/actions/workflows/youtube-upload.yml/dispatches", "-f", "ref=main")
            print("予約投稿を動かした")
