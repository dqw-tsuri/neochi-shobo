"""「なーにー？」だけの聞きくらべ（2026/12/29 ボス「なーの段階で雑音、にーで雑音」）。
雑音の元の候補: ①naani() が「なー」「にー」を1.4〜1.5倍にのばしている ②のばす音を高くしている ③問いかけの上げ。
1つずつ外して、どれで消えるかを聞き分けられるようにする。"""
import os, subprocess, sys, json, io, wave
sys.path.insert(0, os.path.dirname(__file__))
import neochi as N

def clip(name, text, naani=True, keep_len=False):
    orig = N.naani
    if not naani:
        N.naani = lambda q: q
    elif keep_len:
        def nl(q):
            lens = [[m.get("vowel_length") for m in p["moras"]] for p in q["accent_phrases"]]
            q = orig(q)
            for p, ls in zip(q["accent_phrases"], lens):
                for m, l in zip(p["moras"], ls):
                    m["vowel_length"] = l
            return q
        N.naani = nl
    pcm = N.silence(0.3) + N.tts(text) + N.silence(0.5)
    N.naani = orig
    N.write_wav("/tmp/s.wav", pcm)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", "/tmp/s.wav", "-b:a", "160k", f"samples/{name}.mp3"], check=True)
    return f"{name}: {N.kana(text)}"

N.vv_wait(); N.apply_dict()
os.makedirs("samples", exist_ok=True)
for f in os.listdir("samples"):
    os.remove(f"samples/{f}")
out = [
    clip("1_今の作り方", "「なーにー？」"),
    clip("2_のばしの長さを足さない", "「なーにー？」", keep_len=True),
    clip("3_特別な直しなし", "「なーにー？」", naani=False),
    clip("4_なーに？", "「なーに？」", naani=False),
    clip("5_なあに？", "「なあに？」", naani=False),
]
open("samples/yomi.txt", "w").write("\n".join(out) + "\n雑音の疑い: " + (" / ".join(N.NOISY) or "なし") + "\n")
print(open("samples/yomi.txt").read())
