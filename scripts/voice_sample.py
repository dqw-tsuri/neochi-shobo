"""声の聞きくらべ（2026/12/29 ボス「Gのままにしよう。それでも雑音は消す。なーにーのにーで上がる所に雑音」）。
本番と同じ tts（neochi.py）で作る。G＝ならしなし（前と同じ）／G2＝急な上がりをならした版。"""
import os, subprocess, sys
sys.path.insert(0, os.path.dirname(__file__))
import neochi as N

LINES = [
    "雨の音が、窓をやさしくたたいていました。",
    "〔緊〕そのとき、玄関のドアが、ゆっくりと開きました。",
    "〔驚〕「お母さん、ただいま。」",
    "〔哀〕歩美は、すぐには言葉が出ませんでした。",
    "「なーにー？　こんな夜中に。」",
    "「ほんとうに、帰ってきたの？」",
    "〔嬉〕「おかえり。よく、帰ってきたね。」",
    "〔余〕台所から、カレーのにおいがしていました。",
]

def make(name, smooth):
    N.SMOOTHED.clear(); N.NOISY.clear()
    if not smooth:
        N.JUMP_UP, N.END_UP, N.ASK_UP = 9, 9, 9
    else:
        N.JUMP_UP, N.END_UP, N.ASK_UP = 0.28, 0.06, 0.12
    pcm = N.silence(0.4) + N.synth_all(LINES, workers=2)
    N.write_wav("/tmp/s.wav", pcm)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", "/tmp/s.wav", "-b:a", "160k", f"samples/{name}.mp3"], check=True)
    return list(N.SMOOTHED)

N.vv_wait(); N.apply_dict()
os.makedirs("samples", exist_ok=True)
for f in os.listdir("samples"):
    os.remove(f"samples/{f}")
make("G_ならしなし", False)
sm = make("G2_急な上がりをならした", True)
out = "".join(f"{l}\n  {N.kana(l)}\n" for l in LINES)
out += "\nならした所:\n" + "".join(f"- {x}\n" for x in sm)
# どれだけ上がっていたか（ならす前の数字）
N.SMOOTHED.clear(); N.JUMP_UP, N.END_UP, N.ASK_UP = 0, 0, 0
for l in LINES:
    _, tone, _ = N.parse_line(l)
    N.smooth_pitch(N.cap_pitch(N.query(l)), l, N.TONES[tone][2] if tone else 0.9)
out += "\nならす前の、いちばん大きい上がり（行ごと）:\n" + "".join(f"- {x}\n" for x in N.SMOOTHED)
open("samples/yomi.txt", "w").write(out)
print(out)
