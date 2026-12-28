"""声の聞きくらべ（2026/12/29 ボス）:
・抑揚はセリフだけ（前に選んだ強さ C）。地の文は今までどおり
・セリフの型を増やす: 怒（怒っている）・子（子どもっぽい・語尾をのばす「ただいまー」）
・のばした所・語尾を上げた所の雑音を消す（のばす音の高さを平らに・語尾の上げを小さく・行の頭と終わりをなめらかに・雑音が出たら弱めて作り直す）"""
import array, json, os, subprocess, sys, wave, io
sys.path.insert(0, os.path.dirname(__file__))
import neochi as N

LINES = [
    ("地", "玄関のほうで、元気な声がしました。"),
    ("子", "「ただいまー！」"),
    ("地", "永亜が、どろだらけのくつのまま、かけこんできます。"),
    ("怒", "「こら！くつを脱いでから、あがりなさい！」"),
    ("子", "「えー。だってね、きいてきいてー！」"),
    ("嬉", "「はいはい。なあに？」"),
    ("余", "歩美は、思わず笑ってしまいました。"),
]
# 型: (声のスタイル, 速さ, 高さ, 抑揚, 後ろの間)。抑揚を上げるのはセリフ（怒・子・嬉）だけ
TONE = {  # 2026/12/29 ボス「雑音が多すぎ。前の方がいい」→ Gと同じ作り方に戻す。怒りの声・高さの上げ・行の頭と終わりの加工はやめる
    "地": ("ノーマル", 0.90, -0.02, 0.90, 0.7),
    "余": ("ノーマル", 0.80, -0.04, 0.90, 1.6),
    "嬉": ("ノーマル", 0.86, 0.02, 1.35, 1.0),
    "怒": ("ノーマル", 0.94, 0.00, 1.25, 0.7),   # 怒りの声（ザラつく）は使わない。少し速く・抑揚で強さを出す
    "子": ("ノーマル", 0.93, 0.02, 1.35, 0.8),   # 高さは上げない（雑音の元）。のばしは台本の「ー」で
}

def styles():
    for s in json.loads(N.http(f"{N.VV}/speakers")):
        if s["name"] == "暁記ミタマ":
            return {st["name"]: st["id"] for st in s["styles"]}

def smooth(q):
    """のばす音（長い母音）は1つ前の高さより上げない。語尾の上げ（？）は1つ前より少しだけ上に。"""
    prev = None
    for p in q.get("accent_phrases") or []:
        for i, m in enumerate(p["moras"]):
            if m.get("pitch", 0) <= 0:
                continue
            if prev is not None:
                long_ = m["text"] == "ー" or (m.get("vowel_length") or 0) > 0.22
                last = i == len(p["moras"]) - 1
                if long_ and m["pitch"] > prev:
                    m["pitch"] = prev
                elif last and p.get("is_interrogative") and m["pitch"] > prev + 0.25:
                    m["pitch"] = prev + 0.25
            prev = m["pitch"]
    return q

def fade(pcm, fin=0.015, fout=0.06):
    a = array.array("h", pcm)
    n1, n2 = int(N.SR * fin), int(N.SR * fout)
    for i in range(min(n1, len(a))):
        a[i] = int(a[i] * i / n1)
    for i in range(min(n2, len(a))):
        a[-1 - i] = int(a[-1 - i] * i / n2)
    return a.tobytes()

def synth(text, sid, sp, pi, it, log):
    for t in range(4):
        q = smooth(N.cap_pitch(N.query(text.strip("「」"))))
        q.update(N.VOICE); q.update(speedScale=sp, pitchScale=pi, intonationScale=it)
        wav = N.http(f"{N.VV}/synthesis?speaker={sid}", json.dumps(q).encode(), {"Content-Type": "application/json"})
        with wave.open(io.BytesIO(wav)) as w:
            pcm = w.readframes(w.getnframes())
        before = len(N.NOISY)
        a = array.array("h", pcm)
        N.noise_check(text, a, q)
        peak = max(abs(x) for x in a)
        if len(N.NOISY) == before and peak < 31000:
            log.append(f"{text}: 雑音なし" + (f"（{t}回弱めて作り直した）" if t else ""))
            return pcm
        it, pi = it - 0.08, pi - 0.015   # 雑音・割れが出たら、抑揚と高さを少し下げて作り直す
    log.append(f"{text}: 雑音が残った（要確認）")
    return pcm

N.vv_wait()
N.apply_dict()
os.makedirs("samples", exist_ok=True)
for f in os.listdir("samples"):
    os.remove(f"samples/{f}")
st = styles()
log, pcm = [], N.silence(0.4)
for kind, text in LINES:
    style, sp, pi, it, gap = TONE[kind]
    pcm += synth(text, st[style], sp, pi, it, log) + N.silence(gap)
N.write_wav("/tmp/s.wav", pcm)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", "/tmp/s.wav", "-b:a", "160k", "samples/I_前の作り方＋セリフの型.mp3"], check=True)
open("samples/yomi.txt", "w").write("".join(f"〔{k}〕{t}\n  {N.kana(t.strip('「」'))}\n" for k, t in LINES) + "\n" + "\n".join(log) + "\n")
print(open("samples/yomi.txt").read())
