"""声の聞きくらべ（2026/12/29 ボス「Cでいい。もうちょい抑揚を。他の文で。抑揚のパターンも。もっと人間ぽく」）。
同じ文を、C（前に選んだ強さ）／E（少し強め）／F（もっと強め）で作り、samples/ に mp3 を置く。声は暁記ミタマ ノーマル。"""
import json, os, subprocess, sys, wave, io
sys.path.insert(0, os.path.dirname(__file__))
import neochi as N

# 場面の型（台本の行の頭に〔型〕を付けて使う予定）
LINES = [
    ("地", "雨の音が、窓をやさしくたたいていました。"),
    ("緊", "そのとき、玄関のドアが、ゆっくりと開きました。"),
    ("驚", "「お母さん、ただいま。」"),
    ("哀", "歩美は、すぐには言葉が出ませんでした。"),
    ("嬉", "「おかえり。よく、帰ってきたね。」"),
    ("余", "台所から、カレーのにおいがしていました。"),
]
# 型ごとの読み方: (速さ, 高さ, 抑揚, 後ろの間)。抑揚だけを C→E→F で強くする
BASE = {
    "地": (0.90, -0.02, 0.6),
    "静": (0.85, -0.05, 1.0),
    "緊": (0.82, -0.04, 1.2),
    "驚": (0.92, 0.03, 0.8),
    "哀": (0.82, -0.06, 1.2),
    "嬉": (0.86, 0.02, 1.1),
    "余": (0.80, -0.04, 1.6),
}
INTON = {  # 抑揚の強さ
    "C": {"地": 1.10, "静": 0.95, "緊": 1.05, "驚": 1.30, "哀": 0.95, "嬉": 1.35, "余": 1.00},
    "E": {"地": 1.25, "静": 1.05, "緊": 1.20, "驚": 1.50, "哀": 1.05, "嬉": 1.55, "余": 1.15},
    "F": {"地": 1.40, "静": 1.15, "緊": 1.35, "驚": 1.70, "哀": 1.15, "嬉": 1.75, "余": 1.25},
}

def sid():
    for s in json.loads(N.http(f"{N.VV}/speakers")):
        if s["name"] == "暁記ミタマ":
            return {st["name"]: st["id"] for st in s["styles"]}["ノーマル"]

def synth(text, spk, sp, pi, it):
    q = N.cap_pitch(N.query(text.strip("「」")))
    q.update(N.VOICE); q.update(speedScale=sp, pitchScale=pi, intonationScale=it)
    wav = N.http(f"{N.VV}/synthesis?speaker={spk}", json.dumps(q).encode(), {"Content-Type": "application/json"})
    with wave.open(io.BytesIO(wav)) as w:
        return w.readframes(w.getnframes())

N.vv_wait()
N.apply_dict()   # 本番と同じ辞書を使う
os.makedirs("samples", exist_ok=True)
for f in os.listdir("samples"):
    os.remove(f"samples/{f}")
spk = sid()
names = {"C": "C_前に選んだ強さ", "E": "E_少し強め", "F": "F_もっと強め"}
for lv, name in names.items():
    pcm = N.silence(0.4)
    for kind, text in LINES:
        sp, pi, gap = BASE[kind]
        pcm += synth(text, spk, sp, pi, INTON[lv][kind]) + N.silence(gap)
    N.write_wav("/tmp/s.wav", pcm)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", "/tmp/s.wav", "-b:a", "160k", f"samples/{name}.mp3"], check=True)
open("samples/yomi.txt", "w").write("".join(f"〔{k}〕{t}\n  {N.kana(t.strip('「」'))}\n" for k, t in LINES))
print(open("samples/yomi.txt").read())
