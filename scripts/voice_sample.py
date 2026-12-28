"""声の聞きくらべ（2026/12/29 ボス「ミタマのノーマルに。場面で抑揚を。人が読んでいるのに近く」）。
同じ15秒ほどの文を、A=今の声（ささやき）/ B=ノーマル（今の設定のまま）/ C=ノーマル＋場面の抑揚 で作り、samples/ に mp3 を置く。"""
import json, os, subprocess, sys, wave, io, urllib.request
sys.path.insert(0, os.path.dirname(__file__))
import neochi as N

LINES = [
    ("静", "小さな泣き声が、部屋にひろがりました。"),
    ("嬉", "「生まれてきてくれて、ありがとう。」"),
    ("地", "歩美は、何度もその名前を呼びました。"),
]
# 場面ごとの読み方（C）。人が読むときのように、場面で速さ・高さ・抑揚・間を少しずつ変える
TONE = {
    "地": dict(speedScale=0.90, pitchScale=-0.02, intonationScale=1.10, gap=0.7),
    "静": dict(speedScale=0.84, pitchScale=-0.05, intonationScale=0.95, gap=1.0),
    "嬉": dict(speedScale=0.86, pitchScale=0.01, intonationScale=1.35, gap=1.1),
}

def styles():
    sp = json.loads(N.http(f"{N.VV}/speakers"))
    for s in sp:
        if s["name"] == "暁記ミタマ":
            return {st["name"]: st["id"] for st in s["styles"]}
    raise SystemExit("暁記ミタマが見つからない")

def synth(text, sid, params):
    q = N.cap_pitch(N.query(text.strip("「」")))
    q.update(N.VOICE); q.update({k: v for k, v in params.items() if k != "gap"})
    wav = N.http(f"{N.VV}/synthesis?speaker={sid}", json.dumps(q).encode(), {"Content-Type": "application/json"})
    with wave.open(io.BytesIO(wav)) as w:
        return w.readframes(w.getnframes())

def make(name, sid, tone, sad=None):
    pcm = N.silence(0.4)
    for kind, text in LINES:
        p = TONE[kind] if tone else {}
        use = sad if (sad and kind == "嬉") else sid   # D: 泣きながらの一言だけ「哀しみ」の声
        pcm += synth(text, use, p) + N.silence(p.get("gap", 0.5 + N.SENT_GAP))
    N.write_wav(f"/tmp/{name}.wav", pcm)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", f"/tmp/{name}.wav", "-b:a", "160k", f"samples/{name}.mp3"], check=True)

N.vv_wait()
st = styles()
open("samples/styles.txt", "w").write("暁記ミタマのスタイル: " + ", ".join(st) + "\n" + "".join(N.kana(t.strip("「」")) + "\n" for _, t in LINES))
os.makedirs("samples", exist_ok=True)
make("A_今のささやき", st["ささやき"], False)
make("B_ノーマル", st["ノーマル"], False)
make("C_ノーマル＋場面の抑揚", st["ノーマル"], True)
make("D_Cの泣きの一言だけ哀しみ", st["ノーマル"], True, sad=st["哀しみ"])
print(open("samples/styles.txt").read())
