"""寝落ち書房（YouTube・名作朗読）の全自動制作。GitHub Actions で動かす。

フォルダ: youtube/neochi/episodes/<YYYY-MM-DD>-<slug>/
  request.json  … {"author": "新美南吉", "title": "手袋を買いに", "publish": "2026-11-20"}（Claude が置く）
  ↓ fetch（自動）
  source.txt / script.draft.txt / check.md … 青空文庫の本文と、読み上げ用に1行60字以内に分けた下書き
  ↓ Claude が読み仮名を直して script.txt、作品ごとの紹介文などを episode.json に書く
  ↓ build（自動）
  out/ … 本編 mp4・ショート mp4・サムネ png（リポジトリには入れず、GitHub のリリースに置く）
  upload.md … タイトル・説明文・タグ・公開日時（コピペ用）
  done.json … できたもののリンク

2つの作り方（2026/11/23 ボス「どちらでも対応できるように」）:
  ① 青空文庫の名作 … request.json を置く → 上の流れ（episode.json の kind は省略＝"aozora"）
  ② ボスの依頼のオリジナル … request.json は置かず、Claude が書いた script.txt と episode.json を置く
     episode.json に "kind": "original"（author は不要。サムネ・説明文は「寝落ち書房オリジナル」になる）
  どちらも "total_min" で本編の長さ（分）を決められる（省略は60）。朗読が長いときは、朗読のあと波の音を最低5分
  "chapter_pattern"（正規表現）に合う行があれば、そこを説明文のチャプターにする（オリジナルは「〜めのおはなし。」が既定）

使い方: python scripts/neochi.py auto     （やることがあるフォルダを全部処理）
        python scripts/neochi.py selftest （声と絵なしで組み立てだけ試す）
"""
import base64, concurrent.futures as cf, csv, io, json, math, os, re, shutil, subprocess, sys, time
import urllib.parse, urllib.request, urllib.error, wave, zipfile

ROOT = "youtube/neochi/episodes"
ASSETS = "youtube/neochi/assets"
VV = os.environ.get("VOICEVOX_URL", "http://localhost:50021")
SPEAKER = 122  # 暁記ミタマ ノーマル（2026/11/15 エンジン0.26.1で確認）。実際は下の VOICES を名前で引いて使う
# 声（2026/12/5 ボス決定）: 語り＝暁記ミタマ ささやき（なーにーの回から）／男性のセリフ＝離途 シリアス
# script.txt で行の頭に「〔男〕」を付けた行が男性の声になる（〔男〕は読まない・字数にも数えない）
VOICES = {"narrator": ("暁記ミタマ", "ノーマル"), "male": None}  # 2026/12/29 ボス「これからはミタマのノーマル」。前は ささやき。 2026/12/5 ボス「男性やめよう。声がかすれすぎ」→ 〔男〕の行も語りの声で読む（印は残してよい）
MALE_MARK = "〔男〕"
_SPK = {}


def speaker_id(role):
    """VOICEVOX の /speakers から、名前とスタイル名で番号を引く（番号を決め打ちしない）。"""
    if role in _SPK:
        return _SPK[role]
    name, style = VOICES[role]
    sp = json.loads(http(f"{VV}/speakers"))
    for s_ in sp:
        if s_["name"] == name:
            names = [st["name"] for st in s_["styles"]]
            for st in s_["styles"]:
                if st["name"] == style or (style == "ささやき" and st["name"] in ("囁き", "ささやき", "ウィスパー")):
                    _SPK[role] = st["id"]
                    log(f"  声 {role}: {name}／{st['name']}（{st['id']}）")
                    return st["id"]
            raise SystemExit(f"{name} にスタイル「{style}」がない: {names}")
    raise SystemExit(f"VOICEVOX に {name} がない（エンジンが古い？）: {[x['name'] for x in sp]}")


# 場面の型（2026/12/29 ボス「Gのままにしよう」）: 行の頭に〔静〕〔緊〕〔哀〕〔余〕〔嬉〕〔驚〕を付ける（読まない）。
# (速さ, 高さ, 抑揚, 次の文までの間)。抑揚を上げるのはセリフ（嬉・驚）だけ。地の文は VOICE のまま
TONES = {
    "静": (0.85, -0.05, 0.90, 1.0),
    "緊": (0.82, -0.04, 0.90, 1.2),
    "哀": (0.82, -0.06, 0.90, 1.2),
    "余": (0.80, -0.04, 0.90, 1.6),
    "嬉": (0.86, 0.02, 1.35, 1.0),
    "驚": (0.92, 0.03, 1.30, 0.8),
}
DIALOGUE_TONE = "嬉"   # 型の付いていない「」のセリフ
TAG_RE = re.compile(r"^〔(男|静|緊|哀|余|嬉|驚)〕")


def parse_line(text):
    """行の頭の印を外して (声, 型, 本文) を返す。〔男〕と型はどちらが先でもよい。"""
    role, tone = "narrator", None
    while True:
        m = TAG_RE.match(text)
        if not m:
            break
        if m.group(1) == "男":
            role = "male" if VOICES.get("male") else "narrator"
        else:
            tone = m.group(1)
        text = text[m.end():].strip()
    if tone is None and text.startswith("「"):
        tone = DIALOGUE_TONE
    return role, tone, text


def split_role(text):
    role, _, body = parse_line(text)
    return role, body


def credit_names(lines):
    names = [VOICES["narrator"][0]]
    if VOICES.get("male") and any(l and l.startswith(MALE_MARK) for l in lines):
        names.append(VOICES["male"][0])
    return " / ".join(f"VOICEVOX:{n}" for n in names)
VOICE = {"speedScale": 0.90, "pitchScale": -0.03, "intonationScale": 0.90, "volumeScale": 1.00,
         "pauseLengthScale": 1.00, "prePhonemeLength": 0.10, "postPhonemeLength": 0.80}
SR = 24000
TOTAL_SEC = 60 * 60       # 本編は約60分（朗読のあとは波の音）
MIN_WAVE_SEC = 5 * 60     # 2026/12/28 ボス「最後の五分は海の映像と波の音。これ絶対」
MAX_WAVE_SEC = 5 * 60
MAX_LINE = 150   # 2026/12/19 ボス「文が変な切り方」→ 文の途中では切らない（150字を超える文だけ読点で分ける）
SENT_GAP = 0.5   # 2026/12/19 ボス「文と文の間を0.5秒くらい長く。ぶつ切りの連続に聞こえる」
FONT_SERIF = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc"
FONT_SANS = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
STYLE = ("soft watercolor picture-book illustration, deep navy and indigo night palette, gentle moonlight, "
         "calm sleepy mood, simple composition with one main subject, generous empty space on the left, "
         "no text, no letters, no logos, no watermark")


def log(*a):
    print(*a, flush=True)


def http(url, data=None, headers=None, timeout=300):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def sh(*cmd):
    log("$", " ".join(cmd)[:300])
    subprocess.run(cmd, check=True)


# ---------------------------------------------------------------- 青空文庫
def aozora_find(author, title):
    raw = http("https://www.aozora.gr.jp/index_pages/list_person_all_extended_utf8.zip", timeout=180)
    z = zipfile.ZipFile(io.BytesIO(raw))
    rows = list(csv.reader(io.StringIO(z.read(z.namelist()[0]).decode("utf-8-sig"))))
    head = rows[0]
    ci = {k: i for i, k in enumerate(head)}
    cand = []
    for r in rows[1:]:
        name = r[ci["姓"]] + r[ci["名"]]
        if r[ci["作品名"]] == title and name == author.replace(" ", ""):
            cand.append(r)
    if not cand:
        raise SystemExit(f"青空文庫で見つからない: {author}「{title}」")
    # 新字新仮名を優先
    cand.sort(key=lambda r: (r[ci["文字遣い種別"]] != "新字新仮名",))
    r = cand[0]
    death = r[ci["没年月日"]]
    return {"zip": r[ci["テキストファイルURL"]], "card": r[ci["図書カードURL"]], "kana": r[ci["文字遣い種別"]],
            "died": death, "copyright": r[ci["作品著作権フラグ"]], "teihon": r[ci["底本名1"]]}


def aozora_clean(text):
    text = text.replace("\r\n", "\n")
    # 冒頭の記号説明（-------で囲まれた部分）を除く
    text = re.sub(r"\n-{20,}\n.*?\n-{20,}\n", "\n", text, count=1, flags=re.S)
    # 底本以降を除く
    text = re.split(r"\n\s*底本[：:]", text)[0]
    lines = text.split("\n")
    title_block = lines[:2]
    body = "\n".join(lines[2:])
    gaiji = re.findall(r"※［＃[^］]*］", body)
    body = re.sub(r"※［＃[^］]*］", "〓", body)     # 外字は目印にして、Claude が直す
    body = re.sub(r"［＃[^］]*］", "", body)          # 注記
    body = re.sub(r"《[^》]*》", "", body)            # ルビ
    body = body.replace("｜", "")
    body = re.sub(r"[ 　]+\n", "\n", body)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return title_block, body, gaiji


def split_lines(body):
    """1文ずつ（150字を超える文だけ読点で分ける）。段落の切れ目は空行で残す。"""
    out = []
    for para in body.split("\n"):
        para = para.strip().lstrip("　")
        if not para:
            if out and out[-1] != "":
                out.append("")
            continue
        sents = re.findall(r".+?(?:[。！？!?]+[」』）]*|$)", para)
        for s in sents:
            s = s.strip()
            while len(s) > MAX_LINE:
                cut = max((m.end() for m in re.finditer(r"[、，]", s[:MAX_LINE])), default=0)
                if cut < 15:
                    cut = MAX_LINE
                out.append(s[:cut])
                s = s[cut:]
            if s:
                out.append(s)
        if out and out[-1] != "":
            out.append("")
    return out


def step_fetch(d):
    req = json.load(open(f"{d}/request.json"))
    info = aozora_find(req["author"], req["title"])
    log("青空文庫:", info)
    if info["copyright"] not in ("なし", ""):
        raise SystemExit(f"著作権が残っている作品: {req}")
    tz = zipfile.ZipFile(io.BytesIO(http(info["zip"])))
    txt = tz.read([n for n in tz.namelist() if n.endswith(".txt")][0]).decode("cp932", "ignore")
    _, body, gaiji = aozora_clean(txt)
    lines = split_lines(body)
    open(f"{d}/source.txt", "w").write(body + "\n")
    open(f"{d}/script.draft.txt", "w").write("\n".join(lines) + "\n")
    chars = sum(len(l) for l in lines)
    est_min = chars / 330  # 話速0.95でおよそ1分330字（下調べの実測から）
    kanji = sorted(set(re.findall(r"[一-龥々]{2,}", body)), key=lambda w: -len(w))
    chk = [f"# {req['author']}「{req['title']}」の読み上げ前チェック", "",
           f"- 図書カード: {info['card']}", f"- 文字遣い: {info['kana']} / 没年月日: {info['died']} / 作品著作権: {info['copyright'] or 'なし'}",
           f"- 底本: {info['teihon']}", f"- 本文 {chars} 字・{len([l for l in lines if l])} 行。朗読の長さの目安 約{est_min:.0f}分",
           f"- 外字（〓の所）: {len(gaiji)} 個 " + " ".join(gaiji[:20]),
           "", "## Claude がやること",
           "1. script.draft.txt を script.txt にコピーし、読み間違えやすい語をひらがなに直す（人名・古い言い回し・数字・〓）",
           "2. episode.json を書く（intro: 作品の背景を自分の言葉で1〜2文 / ending_line: 作品に合わせた余韻の1文 / image_prompt: 主役1つの英語の絵の説明）",
           "", "## 2字以上の漢字語（読みを確かめる候補）", "", "、".join(kanji[:300])]
    open(f"{d}/check.md", "w").write("\n".join(chk) + "\n")
    meta = {**req, **{k: info[k] for k in ("card", "kana", "died", "teihon")}, "chars": chars, "est_min": round(est_min, 1)}
    json.dump(meta, open(f"{d}/source.json", "w"), ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- 声
def vv_wait():
    for _ in range(90):
        try:
            return http(f"{VV}/version", timeout=5).decode()
        except Exception:
            time.sleep(4)
    raise SystemExit("VOICEVOX エンジンにつながらない")


JOIN = ("ノ", "ト")  # 1音だけで切れてしまう「の」「と」（2026/11/23 ボス「切り方・イントネーションもきっちり」）
PROC = "join3-v2voices"      # 声の作り方を変えたら名前を変える（読みのチェックがやり直しになる）


def fix_phrases(q):
    """「ねむっている／の」「こつ、こつ、と／いう」のように、の・と が1音だけのかたまりになって
    そこだけ高く読まれるのを直す。前のかたまりに区切りがなければ前にくっつけ、
    前に読点があれば次のかたまりの頭にくっつける（山の位置は1つずらす）。"""
    ph = q.get("accent_phrases") or []
    i = 0
    while i < len(ph):
        p = ph[i]
        if len(p["moras"]) == 1 and p["moras"][0]["text"] in JOIN:
            prev = ph[i - 1] if i > 0 else None
            nxt = ph[i + 1] if i + 1 < len(ph) else None
            if prev and not prev.get("pause_mora"):
                prev["moras"] += p["moras"]
                prev["pause_mora"] = p.get("pause_mora")
                prev["is_interrogative"] = p.get("is_interrogative", False)
                del ph[i]; continue
            if nxt and not p.get("pause_mora"):
                nxt["moras"] = p["moras"] + nxt["moras"]
                nxt["accent"] += 1
                del ph[i]; continue
            if prev and p["moras"][0]["text"] == "ト" and p.get("pause_mora"):
                # 「〜だな」と、ごんは … の「と」は、かぎかっこの終わりにくっつけて読む（「〜だなと、」）
                prev["moras"] += p["moras"]
                prev["pause_mora"] = p.get("pause_mora")
                del ph[i]; continue
        prev = ph[i - 1] if i > 0 else None
        if prev and not prev.get("pause_mora") and p["moras"][0]["text"] == "ン":
            # 「ある/んだな」「いう/んじゃ」の「ん」から始まるかたまりは前にくっつける
            prev["moras"] += p["moras"]
            prev["pause_mora"] = p.get("pause_mora")
            prev["is_interrogative"] = p.get("is_interrogative", False)
            del ph[i]; continue
        if prev and not prev.get("pause_mora") and len(p["moras"]) == 1 and p["moras"][0]["text"] == "ア":
            # 「〜もんだなア」「〜んじゃア」の、のばす「ア」だけが山にならないように
            prev["moras"] += p["moras"]
            prev["pause_mora"] = p.get("pause_mora")
            del ph[i]; continue
        i += 1
    return q


NAANI = ("ナ", "ニ")  # ママの口ぐせ「なーにー！？」（2026/11/29 ボス「クールポコの言い方に近いイントネーションで」）


NAANI_STYLE = False  # 2026/12/29 ボス: 「なーにー」をのばして上げる言い方は雑音が出る → 使わない。台本は「なあに？」と書く

def naani(q):
    if not NAANI_STYLE:
        return q
    """「なーにー」のかたまりだけ、クールポコ風の言い方にする:
    「なぁ〜」は低めから少し上げてのばし、「にぃ〜」で高く上げて、最後は問いかけでさらに上がる。
    ほかの言葉には何もしない（「なーにー」を含む台本だけに効く）。"""
    for p in q.get("accent_phrases") or []:
        ms = p["moras"]
        for i in range(len(ms) - 3):
            a, b, c, d = ms[i:i + 4]
            if (a["text"] == "ナ" and b["text"] in ("ー", "ア") and c["text"] == "ニ" and d["text"] in ("ー", "イ")):
                vals = [m["pitch"] for m in ms if m.get("pitch", 0) > 0] or [5.8]
                base = sum(vals) / len(vals)
                # 2026/12/5 ボス「にーが雑音」: 上げすぎ（+0.65＋問いかけ）で声が割れた → 上げ幅を小さくし、問いかけの上げはしない
                # 2026/12/5 2回目: 雑音の正体は「にー」のあとに VOICEVOX が足す問いかけの音（もう一段高い「イ」）とのつなぎ目。
                # 問いかけを切り、「にー」の中でなめらかに上げきる。のばしすぎも息っぽくなるので短めに
                for m, dp, k in ((a, -0.05, 1.4), (b, 0.05, 1.5), (c, 0.18, 1.2), (d, 0.26, 1.35)):
                    m["pitch"] = base + dp
                    m["vowel_length"] = m.get("vowel_length", 0.1) * k
                if i + 4 == len(ms):
                    p["is_interrogative"] = False
                if i == 0:
                    p["accent"] = 4 if len(ms) >= 4 else len(ms)
    return q


PITCH_MAX_UP = 0.30  # 文の平均より、これ以上は上げない（log ピッチ。約1.35倍。高すぎると声が割れる・2026/12/5）


def cap_pitch(q):
    """高すぎる音を、声が割れない高さに抑える（全部の行に効く）。問いかけの語尾の上げも弱める。"""
    vals = [m["pitch"] for p in q.get("accent_phrases") or [] for m in p["moras"] if m.get("pitch", 0) > 0]
    if not vals:
        return q
    vals.sort()
    base = vals[len(vals) // 2]
    for p in q.get("accent_phrases") or []:
        for m in p["moras"]:
            if m.get("pitch", 0) > base + PITCH_MAX_UP:
                m["pitch"] = base + PITCH_MAX_UP
    return q


JUMP_UP = 0.28      # となりの音へ上がる幅の上限（log ピッチ）。ふつうのアクセントの上がり（0.2前後）は残し、それより急な上がりだけならす 2026/12/29
END_UP = 0.06       # 行の最後の音は、1つ前よりこれ以上上げない（問いかけ以外）
ASK_UP = 0.12       # 問いかけ（？）の最後の上げの上限
SMOOTHED = []       # 高さをならした行（noise.md に出す）


def smooth_pitch(q, text="", inton=0.90):
    """雑音の元になる「急な上がり」をならす。音は聞けないので、高さの数字で決める:
    ・となりの音より JUMP_UP 以上は上げない ・のばす音（ー・長い母音）は前より上げない
    ・行の最後の音は前より END_UP（問いかけは ASK_UP）までしか上げない"""
    prev, worst, n, pv = None, 0.0, 0, None
    ph = q.get("accent_phrases") or []
    for j, p in enumerate(ph):
        ms = p["moras"]
        for i, m in enumerate(ms):
            if m.get("pitch", 0) <= 0:
                continue
            if prev is not None:
                up = m["pitch"] - prev
                worst = max(worst, up)
                last = j == len(ph) - 1 and i == len(ms) - 1
                k = 0.90 / max(inton, 0.5)   # 抑揚を強くするとVOICEVOXが上がりを広げるので、その分だけ先にせまくする
                lim = JUMP_UP * k
                # のばす音＝「ー」か、子音なしで前と同じ母音（ナア・ニイ のア・イ）。ここで上がるとジジッと鳴る（なーにーの「にー」）
                if m["text"] == "ー" or (not m.get("consonant") and m.get("vowel") == pv) or (m.get("vowel_length") or 0) > 0.22:
                    lim = 0.0
                if last:
                    lim = min(lim, (ASK_UP if p.get("is_interrogative") else END_UP) * k)
                if up > lim:
                    m["pitch"] = prev + lim; n += 1
            prev = m["pitch"]
            pv = m.get("vowel")
    if n:
        SMOOTHED.append(f"{text}（{n}か所・いちばん大きい上がり {worst:.2f}）")
    return q


def fix_toki(q):
    """「とき（時）」が ト'キ（頭が高い）になるのを トキ'（2026/11/20 ボス指摘・CLAUDE.md）に直す。"""
    for p in q.get("accent_phrases") or []:
        ms = p["moras"]
        if len(ms) >= 2 and ms[0]["text"] == "ト" and ms[1]["text"] == "キ" and p.get("accent") == 1:
            p["accent"] = 2
    return q


# ひらがなの言葉のアクセントの直し（辞書だと別の言葉まで変わるので、かたまりのカナで直す）。値は山の位置（かたまりのモーラ数＝平ら）
ACCENT_FIX = {
    "キイテ": 3, "キイテエ": 4,   # 聞いて（平ら）。キ'イテ だと「効いて」に聞こえる 2026/12/29
    "ハイハイ": 1,                # はいはい（ハ'イハイ）2026/12/29
}


def fix_accents(q):
    """ACCENT_FIX のかたまりの山を直す。直したら True。"""
    ch = False
    for p in q.get("accent_phrases") or []:
        k = "".join(m["text"] for m in p["moras"])
        if k in ACCENT_FIX and p["accent"] != ACCENT_FIX[k]:
            p["accent"] = ACCENT_FIX[k]; ch = True
    return ch


def query(text):
    role, text = split_role(text)
    q = json.loads(http(f"{VV}/audio_query?speaker={speaker_id(role)}&text={urllib.parse.quote(text)}", data=b""))
    q = fix_toki(fix_phrases(q))
    if fix_accents(q):
        recalc_pitch(q, role)
    return naani(q)


def recalc_pitch(q, role="narrator"):
    """アクセントの位置を直したら、高さを VOICEVOX に計算し直してもらう。"""
    try:
        ph = json.loads(http(f"{VV}/mora_pitch?speaker={speaker_id(role)}",
                             json.dumps(q["accent_phrases"]).encode(), {"Content-Type": "application/json"}))
        q["accent_phrases"] = ph
    except Exception as e:
        log("  高さの計算し直しに失敗（そのまま使う）:", e)
    return q


def kana_of(q):
    """実際に読ませる形（fix_phrases の後）を、' ＝山・/ ＝区切り・、＝読点・_ ＝無声化で書く。"""
    out = []
    for j, p in enumerate(q.get("accent_phrases") or []):
        s = ""
        for k, m in enumerate(p["moras"], 1):
            s += ("_" if m.get("vowel") in ("A", "I", "U", "E", "O") else "") + m["text"]
            if k == p["accent"]:
                s += "'"
        if p.get("is_interrogative"):
            s += "？"
        out.append(s + ("、" if p.get("pause_mora") else ""))
    return "".join(x if x.endswith("、") or i == len(out) - 1 else x + "/" for i, x in enumerate(out)).rstrip("、")


CLIPPED = []  # 音が割れそうで音量を下げて作り直した行（ログに出す）
NOISY = []    # ジジッという雑音が出ていそうな行（2026/12/5 ボス「雑音になりそうな時もチェック」）


def vowel_spans(q):
    """audio_query から、母音（声が出ている所）の真ん中あたりの時間（秒）を出す。
    VOICEVOX は音の1つずつを 1/93.75 秒のコマに丸めて作るので、同じように丸めて足す
    （丸めないと、長い行のうしろで時間がずれて、さ行などを雑音とまちがえる・2026/12/29）。"""
    FR = 93.75
    sp = q.get("speedScale", 1.0) or 1.0
    fr = lambda sec: int(sec * FR / sp + 0.5) if sec else 0
    t = fr(q.get("prePhonemeLength", 0.1))
    out = []
    for p in q.get("accent_phrases") or []:
        for m in p["moras"]:
            t += fr(m.get("consonant_length") or 0)
            v = fr(m.get("vowel_length") or 0)
            # 「ち・つ・じ・ず・し・す」の い・う は、息の音がのびて自然にザラザラになる（「父と」「ひとつ」など）。雑音ではないので見ない
            # （2026/12/29 できた音を取り出して測った: 1/5の回で残っていた20行は、どれも ち・つ・ず の所だった）
            breathy = m.get("vowel") in ("i", "u") and (m.get("consonant") or "") in ("ch", "ts", "j", "z", "sh", "s")
            if m.get("vowel") not in ("A", "I", "U", "E", "O", "cl", "pau") and v / FR > 0.06 and not breathy:
                out.append(((t + v * 0.25) / FR, (t + v * 0.7) / FR))
            t += v
        pm = p.get("pause_mora")
        if pm:
            t += fr((pm.get("vowel_length") or 0) * q.get("pauseLengthScale", 1.0))
    return out


def noise_check(text, a, q):
    """母音の真ん中（声だけが出ているはずの所）で、急にザラザラ（高い音の成分）が増える所を拾う。
    子音（さ行・しゃ等）はもともとザラザラなので見ない。ささやき声は全体がザラザラなので、行の中で比べる。"""
    n = SR // 100
    fr = []
    for t0, t1 in vowel_spans(q):
        for i in range(int(t0 * SR), int(t1 * SR) - n, n):
            x = a[i:i + n]
            if len(x) < n:
                break
            e = sum(v * v for v in x) / n
            if e < 400 ** 2:
                continue
            d = sum((x[k] - x[k - 1]) ** 2 for k in range(1, n)) / n
            fr.append((d / e, i / SR))
    if len(fr) < 8:
        return
    rs = sorted(r for r, _ in fr)
    ref = rs[int(len(rs) * 0.75)]
    bad = [t for r, t in fr if r > ref * 4 and r > 0.5]
    if len(bad) >= 2:
        NOISY.append(f"{text}（{bad[0]:.1f}秒あたり）")


def tts(text):
    import array
    _, tone, _ = parse_line(text)
    it = TONES[tone][2] if tone else VOICE["intonationScale"]
    q = smooth_pitch(cap_pitch(query(text)), text, it)
    q.update(VOICE)
    if tone:
        sp, pi, it, _ = TONES[tone]
        q.update(speedScale=sp, pitchScale=pi, intonationScale=it)
    vol = VOICE["volumeScale"]
    for _ in range(3):
        q["volumeScale"] = vol
        wav = http(f"{VV}/synthesis?speaker={speaker_id(split_role(text)[0])}", json.dumps(q).encode(), {"Content-Type": "application/json"})
        with wave.open(io.BytesIO(wav)) as w:
            assert w.getframerate() == SR and w.getnchannels() == 1
            pcm = w.readframes(w.getnframes())
        a = array.array("h", pcm)
        peak = max((abs(x) for x in a), default=0)
        if peak < 31000:  # 割れていない
            noise_check(text, a, q)
            return pcm
        CLIPPED.append(text)
        vol *= 0.75  # 割れた（音が上限に当たった）→ 音量を下げて作り直す
    return pcm


def silence(sec):
    return b"\x00\x00" * int(SR * sec)


def synth_all(lines, workers=3, offsets=None):
    """lines: 文字列 or None（段落の間）。順番どおりにつなげた PCM を返す。offsets に各行の始まり（バイト）を入れる。"""
    idx = [i for i, l in enumerate(lines) if l]
    res = {}
    t0 = time.time()
    with cf.ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(tts, lines[i]): i for i in idx}
        for n, f in enumerate(cf.as_completed(futs), 1):
            res[futs[f]] = f.result()
            if n % 50 == 0:
                log(f"  声 {n}/{len(idx)} 行（{time.time()-t0:.0f}秒）")
    pcm, pos = [], 0
    for i, l in enumerate(lines):
        if offsets is not None:
            offsets.append(pos)
        b = res[i] if l else silence(0.7)
        if l and re.search(r"[。！？!?」』）…]$", l.strip()):
            tone = parse_line(l.strip())[1]
            # 文と文のあいだ。型の付いた行は型の間（静かな場面・余韻は長め）。postPhonemeLength の0.8秒があるので、その分を引く
            b += silence(max(SENT_GAP, TONES[tone][3] - 0.3) if tone else SENT_GAP)
        pcm.append(b)
        pos += len(b)
    return b"".join(pcm)


def write_wav(path, pcm):
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm)


# ---------------------------------------------------------------- 読み・アクセントの確認
DICT = "youtube/neochi/dict.json"  # 読み・アクセントの直し（全部の回で使う）: [{"surface","pronunciation","accent_type"}]


def apply_dict():
    """dict.json の言葉を VOICEVOX のユーザー辞書に入れる（イントネーションの直し）。"""
    if not os.path.exists(DICT):
        return 0
    n = 0
    for w in json.load(open(DICT)):
        q = urllib.parse.urlencode({"surface": w["surface"], "pronunciation": w["pronunciation"],
                                    "accent_type": w.get("accent_type", 0), "word_type": w.get("word_type", "COMMON_NOUN"),
                                    "priority": w.get("priority", 8)})
        http(f"{VV}/user_dict_word?{q}", data=b"")
        n += 1
    return n


def kana(text):
    """VOICEVOX がどう読むか（実際に読ませる形。' がアクセントの山、/ と、が区切り）。"""
    return kana_of(query(text))


def script_hash(d):
    import hashlib
    h = hashlib.sha1(open(f"{d}/script.txt", "rb").read())
    h.update(PROC.encode())
    if os.path.exists(DICT):
        # この回の文に出てくる語だけ（ほかの回のために辞書を足しても、読みのチェックをやり直さなくていいように・2026/12/29）
        body = open(f"{d}/script.txt").read() + (open(f"{d}/episode.json").read() if os.path.exists(f"{d}/episode.json") else "")
        used = [w for w in json.load(open(DICT)) if w["surface"] in body]
        h.update(json.dumps(used, ensure_ascii=False, sort_keys=True).encode())
    if os.path.exists(f"{d}/episode.json"):
        # 読み上げる部分だけ（公開日時などを変えても、読みのチェックをやり直さなくていいように）
        ep = json.load(open(f"{d}/episode.json"))
        spoken = {k: ep.get(k) for k in ("kind", "author", "title", "intro", "hook", "question", "ending_line")}
        h.update(json.dumps(spoken, ensure_ascii=False, sort_keys=True).encode())
    return h.hexdigest()[:12]


def step_yomi(d):
    """出す前の読みチェック。全部の行の読みとアクセントを yomi.md に書く。
    Claude が見て、おかしい語は dict.json に足すか script.txt をひらがなに直し、
    yomi_ok に script_hash を書くと組み立てに進む（直したら hash が変わるので、もう一度チェックが要る）。"""
    log("VOICEVOX:", vv_wait(), "/ 辞書", apply_dict(), "語")
    ep = json.load(open(f"{d}/episode.json"))
    opening, ending = frame_lines(ep)
    lines = [l for l in opening + read_script(d) + ending if l]
    with cf.ThreadPoolExecutor(3) as ex:
        ks = list(ex.map(kana, lines))
    out = [f"# 読みのチェック（{ep['title']}）", "",
           f"hash: {script_hash(d)}", "",
           "おかしい読み・アクセントは dict.json に足す（全部の回に効く）か、script.txt をひらがなに直す。",
           "見終わったら、上の hash を yomi_ok に書く。'＝アクセントの山、/＝区切り、_＝無声化。", ""]
    for i, (l, k) in enumerate(zip(lines, ks), 1):
        flag = "⚠ " if re.search(r"[A-Za-z0-9０-９？]", k) else ""
        out.append(f"{i}. {flag}{l}\n   → {k}")
    open(f"{d}/yomi.md", "w").write("\n".join(out) + "\n")
    log("  yomi.md を書いた（Claude のチェック待ち）")


def yomi_checked(d):
    return os.path.exists(f"{d}/yomi_ok") and open(f"{d}/yomi_ok").read().strip() == script_hash(d)


def is_original(ep):
    return ep.get("kind") in ("original", "compile")


def author_label(ep):
    """サムネ・ショートに出す作者の欄。オリジナルは「寝落ち書房オリジナル」。"""
    return "寝落ち書房オリジナル" if is_original(ep) else ep["author"]


def frame_lines(ep):
    title = ep.get("title_say") or ep["title"]  # 読み上げ用の題（記号で区切れて「です」が浮くときに使う・2026/12/5）
    hook = ep.get("hook") or re.findall(r".+?。", ep["intro"])[0]
    if is_original(ep):
        opening = ["いらっしゃいませ、寝落ち書房です。", f"本日のお話は、寝落ち書房のオリジナル、{title}{'というお話です' if re.search('[うくすつぬむるぐぶ]$', title) else 'です'}。", hook]
        last = f"「{title}」、おしまいです。"
    else:
        opening = ["いらっしゃいませ、寝落ち書房です。", f"本日のお話は、{ep['author']}の「{title}」です。", hook]
        last = f"{ep['author']}の「{title}」、おしまいです。"
    if ep.get("question"):
        opening.append(ep["question"])
    opening += ["明かりを少し落として、楽な姿勢になってくださいね。", "それでは、ゆっくりとお聞きください。"]
    ending = [last, ep["ending_line"], "このあとは、しばらく波の音がつづきます。",
              "今夜も、よい夢を。おやすみなさい。"]
    return opening, ending


# ---------------------------------------------------------------- 絵
def gemini_image(prompt, path, aspect):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return False
    for model in [os.environ.get("NEOCHI_IMAGE_MODEL", "gemini-2.5-flash-image"), "gemini-3.1-flash-lite-image"]:
        body = {"contents": [{"parts": [{"text": f"{prompt}. {STYLE}. Aspect ratio {aspect}."}]}],
                "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": aspect}}}
        try:
            d = json.loads(http(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
                                json.dumps(body).encode(), {"Content-Type": "application/json"}))
            parts = d["candidates"][0]["content"]["parts"]
            b64 = next(p["inlineData"]["data"] for p in parts if "inlineData" in p)
            open(path, "wb").write(base64.b64decode(b64))
            log(f"  絵: {model} OK")
            return True
        except urllib.error.HTTPError as e:
            log(f"  絵: {model} HTTP {e.code}")
        except Exception as e:  # noqa
            log(f"  絵: {model} {type(e).__name__}")
    return False


def cf_image(prompt, path):
    """Cloudflare Workers AI の FLUX.1 schnell（無料枠 1日10,000ニューロン・Apache 2.0 で商用可）。正方形で返るので、使うときに16:9へ切る。"""
    acc, tok = os.environ.get("CF_ACCOUNT_ID"), os.environ.get("CF_API_TOKEN")
    if not (acc and tok):
        return False
    body = {"prompt": f"{prompt}. {STYLE}. Main subject centered.", "steps": 8}
    try:
        d = json.loads(http(f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-1-schnell",
                            json.dumps(body).encode(), {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}))
        open(path, "wb").write(base64.b64decode(d["result"]["image"]))
        log("  絵: Cloudflare FLUX.1 schnell OK")
        return True
    except urllib.error.HTTPError as e:
        log(f"  絵: Cloudflare HTTP {e.code} {e.read()[:200]!r}")
    except Exception as e:  # noqa
        log(f"  絵: Cloudflare {type(e).__name__}")
    return False


def make_art(prompt, path, aspect="16:9"):
    """絵の作り方の順番: Cloudflare（無料）→ Gemini（有料キーのとき）→ 無料の夜空の絵。作れたら True。"""
    return cf_image(prompt, path) or gemini_image(prompt, path, aspect)


def fallback_art(path, w, h, seed=1):
    """Gemini が使えないときの無料の絵（夜空・月・星・海）。"""
    import random
    from PIL import Image, ImageDraw, ImageFilter
    rnd = random.Random(seed)
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        t = y / h
        c = (int(10 + 20 * t), int(16 + 30 * t), int(40 + 50 * t))
        for x in range(w):
            px[x, y] = c
    dr = ImageDraw.Draw(img)
    for _ in range(int(w * h / 9000)):
        x, y = rnd.randrange(w), rnd.randrange(int(h * 0.62))
        r = rnd.choice([1, 1, 1, 2])
        a = rnd.randint(120, 255)
        dr.ellipse([x - r, y - r, x + r, y + r], fill=(a, a, min(255, a + 20)))
    mx, my, mr = int(w * 0.72), int(h * 0.24), int(min(w, h) * 0.08)
    glow = Image.new("RGB", (w, h), (0, 0, 0))
    ImageDraw.Draw(glow).ellipse([mx - mr * 3, my - mr * 3, mx + mr * 3, my + mr * 3], fill=(60, 70, 110))
    img = Image.blend(img, Image.composite(glow, img, glow.convert("L").point(lambda v: 255 if v else 0)).filter(ImageFilter.GaussianBlur(mr)), 0.5)
    dr = ImageDraw.Draw(img)
    dr.ellipse([mx - mr, my - mr, mx + mr, my + mr], fill=(250, 240, 205))
    sea_y = int(h * 0.66)
    dr.rectangle([0, sea_y, w, h], fill=(12, 22, 48))
    for i in range(40):
        y = sea_y + int((h - sea_y) * (i / 40) ** 1.6)
        ww = int(mr * (0.6 + i * 0.12))
        a = max(40, 220 - i * 5)
        dr.line([mx - ww, y, mx + ww, y], fill=(a, a - 10, a - 50), width=max(1, i // 12 + 1))
    img.save(path)


def cover(img, w, h):
    from PIL import Image
    s = max(w / img.width, h / img.height)
    img = img.resize((math.ceil(img.width * s), math.ceil(img.height * s)), Image.LANCZOS)
    l, t = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((l, t, l + w, t + h))


def wrap_title(dr, title, font, width):
    """題名を幅に収めて改行する。「、」があればそこで先に切る（行の頭に「、」が来ないように）。"""
    lines = []
    for part in re.split(r"(?<=、)", title):
        cur = ""
        for ch in part:
            if cur and dr.textlength(cur + ch, font=font) > width and ch not in "、。」":
                lines.append(cur); cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
    return lines


def thumbnail(art, out, title, author, avoid=None, strict=False, fixed=None, light=False):
    """サムネ。avoid＝文字をのせてはいけない四角（人の顔など。1280x720の座標 [x1,y1,x2,y2] のリスト）。
    strict＝キャッチ用。「、」で切った1つずつが1行に収まらないとき、言葉の途中で改行せずに止める（2026/12/5 ボス）。"""
    from PIL import Image, ImageDraw, ImageFont
    img = cover(Image.open(art).convert("RGB"), 1280, 720)
    shade = Image.new("L", (1280, 720))
    sd = ImageDraw.Draw(shade)
    for x in range(1280):
        sd.line([x, 0, x, 720], fill=int(max(0, (70 - x * 0.12) if light else (170 - x * 0.28))))
    # light＝明るい回（2026/12/29 ボス「ほんわか明るい感じ」）: 紺の影をやめ、うすい茶色の影と茶色のふちにする
    edge = (70, 38, 22) if light else (10, 14, 32)
    img = Image.composite(Image.new("RGB", (1280, 720), (120, 70, 40) if light else (8, 12, 30)), img, shade)
    dr = ImageDraw.Draw(img)
    avoid = [tuple(b) for b in (avoid or [])]
    parts = re.split(r"(?<=、)", title)
    size = 132 if len(title) <= 5 else 112 if len(title) <= 7 else 100
    sub = 54
    if fixed:  # 2026/12/28 ボス「文字とか幅とか絶対にズレないように」: 全部の回で同じ大きさ・同じ位置にする
        size, sub = fixed, 46

    def layout(size, sub):
        f1 = ImageFont.truetype(FONT_SERIF, size, index=0)
        f2 = ImageFont.truetype(FONT_SERIF, sub, index=0)
        lines = parts if strict else wrap_title(dr, title, f1, 760)
        boxes, y = [], 60
        for ln in lines[:3]:
            boxes.append((64, y, 64 + dr.textlength(ln, font=f1) + 6, y + size + 6))
            y += int(size * 1.18)
        sy = y + 12
        boxes.append((70, sy, 70 + dr.textlength(author, font=f2) + 4, sy + sub + 4))
        return f1, f2, lines, boxes, sy

    def bad(boxes, lines, f1):
        if strict and any(dr.textlength(p_, font=f1) > 760 for p_ in parts):
            return True
        if len(lines) > 3:
            return True
        return any(not (b[2] < a[0] or b[0] > a[2] or b[3] < a[1] or b[1] > a[3]) for b in boxes for a in avoid)

    while True:
        f1, f2, lines, boxes, sy = layout(size, sub)
        if not bad(boxes, lines, f1):
            break
        if size <= 64 or fixed:
            raise ValueError(f"サムネのキャッチが収まらない・顔にかかる: {title}（短くするか、2つに分けて）")
        size -= 4
        sub = max(40, int(size * 0.55))
    y = 60
    for ln in lines[:3]:
        dr.text((64, y), ln, font=f1, fill=(240, 205, 120), stroke_width=6, stroke_fill=edge)
        y += int(size * 1.18)
    dr.text((70, sy), author, font=f2, fill=(245, 245, 245), stroke_width=4, stroke_fill=edge)
    img.save(out)


def short_frame(art, out, title, author, tall=False, length="約60分"):
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
    src = Image.open(art).convert("RGB")
    if tall:  # オーナーの縦長の絵はそのまま全面に。文字の下だけ少し暗く
        bg = cover(src, 1080, 1920)
        shade = Image.new("L", bg.size)
        sd = ImageDraw.Draw(shade)
        for y in range(1920):
            sd.line([0, y, 1080, y], fill=int(max(0, 150 - y * 0.35)) if y < 500 else int(max(0, (y - 1450) * 0.3)))
        bg = Image.composite(Image.new("RGB", bg.size, (8, 12, 30)), bg, shade)
    else:
        bg = cover(src, 1080, 1920).filter(ImageFilter.GaussianBlur(28))
        bg = Image.blend(bg, Image.new("RGB", bg.size, (8, 12, 30)), 0.45)
        fg = cover(src, 1080, 1080)
        bg.paste(fg, (0, 420))
    dr = ImageDraw.Draw(bg)
    size = 96 if len(title) <= 8 else 74
    f1 = ImageFont.truetype(FONT_SERIF, size, index=0)
    tl = wrap_title(dr, title, f1, 960)[:2]
    y = 150 if len(tl) == 1 else 110
    for ln in tl:
        w = dr.textlength(ln, font=f1)
        dr.text(((1080 - w) / 2, y), ln, font=f1, fill=(240, 205, 120), stroke_width=5, stroke_fill=(8, 12, 30))
        y += int(size * 1.15)
    f2 = ImageFont.truetype(FONT_SERIF, 50, index=0)
    w = dr.textlength(author, font=f2)
    dr.text(((1080 - w) / 2, max(290, y + 10)), author, font=f2, fill=(240, 240, 240))
    f3 = ImageFont.truetype(FONT_SANS, 46, index=0)
    for i, t in enumerate([f"続きは本編（{length}）で", "寝落ち書房"]):
        w = dr.textlength(t, font=f3)
        dr.text(((1080 - w) / 2, 1560 + i * 80), t, font=f3, fill=(235, 235, 235))
    bg.save(out)


def short_thumb(art, out, catch, sub, length="約60分", focus=0.5, light=False, fixed=None):
    """ショートのサムネ（縦1080x1920）。2026/12/7 ボス「ショートのサムネの文字が枠に入りきっていない」:
    横長のサムネをショートに付けると、ショート欄で真ん中だけ切られて文字が切れる。同じ絵・同じキャッチの縦長にする。
    focus＝絵の主役の横の位置（0〜1）。fixed＝文字の大きさを全部の回でそろえる（入らなければ止める）。
    上の文字（キャッチ・シリーズ名）と、まん中の絵はかさならない（絵は文字の下から始まる）。"""
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
    dark = (120, 70, 40) if light else (8, 12, 30)
    edge = (70, 38, 22) if light else (8, 12, 30)
    src = Image.open(art).convert("RGB")
    # 上と下は無地（ぼかした絵だと、文字のうしろに人の形がにじむ）
    bg = Image.new("RGB", (1080, 1920), (120, 70, 40) if light else (12, 18, 40))
    dr = ImageDraw.Draw(bg)
    lines = [x for x in re.split(r"(?<=、)", catch) if x]
    size = fixed or 96
    while True:
        f1 = ImageFont.truetype(FONT_SERIF, size, index=0)
        if max(dr.textlength(c, font=f1) for c in lines) <= 980:
            break
        if fixed or size <= 56:
            raise ValueError(f"ショートのサムネのキャッチが横に入らない: {catch}")
        size -= 4
    if len(lines) > 3:
        raise ValueError(f"ショートのサムネのキャッチが3行をこえる: {catch}")
    fs = 50
    f2 = ImageFont.truetype(FONT_SERIF, fs, index=0)
    if dr.textlength(sub, font=f2) > 980:
        raise ValueError(f"ショートのサムネのシリーズ名が横に入らない: {sub}")
    y = 200
    text_y = []
    for c in lines:
        text_y.append(y)
        y += int(size * 1.2)
    sub_y = y + 14
    pic_top = 200 + int(size * 1.2) * 3 + 14 + fs + 40   # 絵の位置は全部の回で同じ（キャッチが2行でも3行でも）
    if sub_y + fs + 20 > pic_top:
        raise ValueError("ショートのサムネの文字が絵にかかる")
    s_ = min(src.width, src.height)
    x0 = min(max(int(focus * src.width) - s_ // 2, 0), src.width - s_)
    bg.paste(src.crop((x0, 0, x0 + s_, s_)).resize((1080, 1080), Image.LANCZOS), (0, pic_top))
    sh_ = Image.new("L", bg.size, 0)
    sd = ImageDraw.Draw(sh_)
    for yy in range(pic_top + 1080 - 260, 1920):
        sd.line([0, yy, 1080, yy], fill=int(255 * min(1, (yy - (pic_top + 820)) / 220) * (0.6 if light else 0.85)))
    bg = Image.composite(Image.new("RGB", bg.size, dark), bg, sh_)
    dr = ImageDraw.Draw(bg)
    for c, ty in zip(lines, text_y):
        w = dr.textlength(c, font=f1)
        dr.text(((1080 - w) / 2, ty), c, font=f1, fill=(240, 205, 120), stroke_width=6, stroke_fill=edge)
    w = dr.textlength(sub, font=f2)
    dr.text(((1080 - w) / 2, sub_y), sub, font=f2, fill=(245, 245, 245), stroke_width=4, stroke_fill=edge)
    f3 = ImageFont.truetype(FONT_SANS, 46, index=0)
    by = min(pic_top + 1080 - 150, 1920 - 190)
    for i, t in enumerate([f"続きは本編（{length}）で", "寝落ち書房"]):
        w = dr.textlength(t, font=f3)
        dr.text(((1080 - w) / 2, by + i * 78), t, font=f3, fill=(245, 245, 245), stroke_width=3, stroke_fill=edge)
    bg.save(out)


def short_focus(ep):
    """ショートの絵の主役の位置。thumb_avoid（顔の四角）のまん中から決める。"""
    if ep.get("short_focus") is not None:
        return ep["short_focus"]
    b = ep.get("thumb_avoid") or []
    if not b:
        return 0.5
    return sum((x[0] + x[2]) / 2 for x in b) / len(b) / 1280


SHORT_SAFE = (150, 1770)   # ショート欄は縦長の絵の上下150ずつを切って見せる（2027/1/1 ボスの画面で確認）


def check_short_thumb(ep):
    """ショート欄の切り方でも、文字が切れず、人の顔が入っているか。だめなら止める（2027/1/1 ボス「忘れないようにプログラムしておけ」）。"""
    n = len([x for x in re.split(r"(?<=、)", ep["thumb_catch"]) if x])
    size = ep.get("thumb_size") or 96
    if 200 < SHORT_SAFE[0] + 20 or 200 + int(size * 1.2) * n + 14 + 50 > SHORT_SAFE[1]:
        raise ValueError("ショートのサムネの文字が、ショート欄で切れる")
    x0 = min(max(short_focus(ep) * 1280 - 360, 0), 560)
    for b in ep.get("thumb_avoid") or []:
        if b[0] < x0 - 1 or min(b[2], 1280) > x0 + 721:
            raise ValueError(f"ショートのサムネで顔が切れる: {b}（episode.json の short_focus で位置を直す）")


def make_wave(path, sec, seed=1):
    e = "0.25+0.75*pow(0.5+0.5*sin(2*PI*t/9.0)*0.7+0.5*sin(2*PI*t/13.7)*0.3\\,2)"
    sh("ffmpeg", "-loglevel", "error", "-y",
       "-f", "lavfi", "-i", f"anoisesrc=color=brown:amplitude=0.6:duration={sec}:seed={seed}",
       "-f", "lavfi", "-i", f"anoisesrc=color=pink:amplitude=0.25:duration={sec}:seed={seed + 1}",
       "-filter_complex", f"[0]lowpass=f=600,volume='{e}':eval=frame[a];[1]highpass=f=1500,lowpass=f=5000,"
       f"volume='pow({e}\\,3)':eval=frame[b];[a][b]amix=inputs=2:weights=1 0.5,volume=1.6,"
       f"afade=t=in:d=6,afade=t=out:st={max(0, sec - 12)}:d=12,aformat=sample_rates={SR}:channel_layouts=mono",
       path)


def still_video(img, audio, out, w, h):
    with wave.open(audio) as wv:
        dur = wv.getnframes() / wv.getframerate()
    sh("ffmpeg", "-loglevel", "error", "-y", "-loop", "1", "-framerate", "1", "-t", f"{dur:.2f}", "-i", img, "-i", audio,
       "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},format=yuv420p",
       "-r", "2", "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "26", "-video_track_timescale", "90000",
       "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-t", f"{dur:.2f}", "-movflags", "+faststart", out)


def loudnorm(src, dst, target):
    """声は聞き取りやすく（-20 LUFS）、波の音は声より静かに（-32 LUFS）。"""
    sh("ffmpeg", "-loglevel", "error", "-y", "-i", src, "-af", f"loudnorm=I={target}:TP=-2:LRA=11",
       "-ar", str(SR), "-ac", "1", dst)


def concat(parts, out):
    lst = out + ".txt"
    open(lst, "w").write("".join(f"file '{os.path.abspath(p)}'\n" for p in parts))
    sh("ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", "-movflags", "+faststart", out)


def hms(sec):
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def read_script(d):
    lines = [l.rstrip("\n") for l in open(f"{d}/script.txt")]
    bad = [l for l in lines if len(split_role(l.strip())[1]) > MAX_LINE]
    if bad:
        raise SystemExit(f"60字を超える行がある: {bad[:3]}")
    if any("〓" in l for l in lines):
        raise SystemExit("外字の目印（〓）が残っている")
    hedge = [l for l in lines if re.search(r"(と|とも)(言われ|いわれ|伝えられ|つたえられ)|諸説", l)]
    if hedge:   # 2026/12/28 ボス「〇〇と言われていた・伝えられています、が邪魔。説明に書け」
        raise SystemExit(f"朗読に「〜と言われて／伝えられて」が残っている（説明文に回す）: {hedge[:3]}")
    out = []
    for l in lines:
        if l.strip():
            out.append(l.strip())
        elif out and out[-1] is not None:
            out.append(None)
    return out


def previous_lines():
    seen = {}
    for d in sorted(os.listdir(ROOT)):
        p = f"{ROOT}/{d}/episode.json"
        if os.path.exists(f"{ROOT}/{d}/done.json") and os.path.exists(p):
            e = json.load(open(p))
            seen[e.get("hook") or e.get("intro", "")] = d
            seen[e.get("ending_line", "")] = d
    return seen


ART_OWNER = "youtube/neochi/ART_BY_OWNER"  # このファイルがあると、オーナーの絵が届くまで組み立てを待つ


STYLE = ("Soft watercolor picture-book illustration. Deep navy night palette with gentle moonlight, "
         "calm and sleepy mood. No text, no letters, no logo, no watermark.")


def art_prompt(scene, kind="wide"):
    """オーナーがGeminiアプリにそのまま貼れる、英語の絵の説明（コピー用）。"""
    if kind == "thumb":
        return (f"{STYLE} Wide 16:9 image for a video thumbnail. {scene}. One main subject, large and clear, "
                "placed on the right half. Keep the upper-left area dark and empty for title text.")
    if kind == "tall":
        return (f"{STYLE} Tall vertical 9:16 image. {scene}. Only one main subject in the middle. "
                "Keep the top quarter dark and empty for title text.")
    return f"{STYLE} Wide 16:9 image. {scene}. Simple composition with few elements, the same characters drawn consistently in every scene."


def image_count(minutes):
    """オーナーの決めた枚数（サムネ込み）: 30分以内3枚・60分以内4枚・90分以内5枚・それより長いと6枚。"""
    return 3 if minutes <= 30 else 4 if minutes <= 60 else 5 if minutes <= 90 else 19  # 2026/12/28 ボス: 2時間＝サムネ1＋18（3枚で一気に）。それまで → 2時間もの＝サムネ1＋9コマ（1回貼るだけで2枚出る・2026/12/5 ボス確定）


def narration_minutes(d):
    """朗読の長さの見込み（本文の文字数から。暁記ミタマ0.90倍速で1分あたり約300字）。"""
    p = f"{d}/script.txt" if os.path.exists(f"{d}/script.txt") else f"{d}/script.draft.txt"
    chars = len(re.sub(r"\s", "", open(p).read())) if os.path.exists(p) else 0
    return chars / 300 + 1


def art_batch_prompt(ep, scenes):
    """1回貼るだけで2枚出るプロンプト（2026/12/5 ボスが試して確定: Geminiは「サムネ1枚＋9コマ1枚」の2枚なら1回で出してくれる）。
    画像1＝大きなサムネ（16:9の1枚）、画像2＝本編9場面（3x3）。届いたら scripts/split_grid.py で thumb.jpg＋art1〜9.jpg。"""
    thumb = ep.get("thumb_scene") or scenes[0]
    if len(scenes) > 9:
        return art_batch_prompt3(ep, scenes)
    scenes = list(scenes)[:9]
    lines = ["Please create TWO separate images in this one reply, one after the other. "
             "Both are for the same bedtime audiobook, in exactly the same art style, colors and characters.",
             f"Style for both images: {STYLE}", "",
             f"IMAGE 1 (thumbnail, one single large wide 16:9 picture, high detail, NOT a grid): {thumb}. "
             "One main subject, large and clear, on the right half. Keep the upper-left area dark and empty for title text.", "",
             "IMAGE 2 (one large LANDSCAPE image, the whole image is wide 16:9 like a TV screen, NOT tall, NOT portrait). "
             "It is laid out as a 3x3 grid of 9 panels, 3 columns x 3 rows, separated by thin plain white gaps, read left to right, top to bottom. "
             "IMPORTANT: every single panel is a HORIZONTAL widescreen frame, 16:9, clearly wider than it is tall, like a still from a movie. "
             "Never draw vertical or portrait panels. Wide calm compositions with lots of space and scenery around the people:"]
    for i, sc in enumerate(scenes, 1):
        lines.append(f"Panel {i}: {sc}.")
    lines += ["", "No text, letters, numbers, logos or watermarks anywhere. Make both images: first IMAGE 1, then IMAGE 2."]
    return "\n".join(lines)


def art_batch_prompt3(ep, scenes):
    """2時間もの（2026/12/28 ボス）: サムネ1＋18場面を3枚で一気に。画像1＝サムネ、画像2＝場面1〜9、画像3＝場面10〜18（どちらも3x3）。
    届いたら scripts/split_grid.py で thumb.jpg＋art1〜18.jpg。"""
    thumb = ep.get("thumb_scene") or scenes[0]
    scenes = list(scenes)[:18]
    grid = ("one large LANDSCAPE image, the whole image is wide 16:9 like a TV screen, NOT tall, NOT portrait. "
            "It is laid out as a 3x3 grid of 9 panels, 3 columns x 3 rows, separated by thin plain white gaps, read left to right, top to bottom. "
            "IMPORTANT: every single panel is a HORIZONTAL widescreen frame, 16:9, clearly wider than it is tall, like a still from a movie. "
            "Never draw vertical or portrait panels. Wide calm compositions with lots of space and scenery around the people:")
    lines = ["Please create THREE separate images in this one reply, one after the other. "
             "All three are for the same bedtime audiobook, in exactly the same art style, colors and characters.",
             f"Style for all images: {ep.get('art_style') or STYLE}", ""]
    if ep.get("art_characters"):
        lines += [f"Characters (draw them exactly the same in every image and every panel): {ep['art_characters']}", ""]
    lines += [f"IMAGE 1 (thumbnail, one single large wide 16:9 picture, high detail, NOT a grid): {thumb}. "
             "One main subject, large and clear, on the right half. " + (ep.get("thumb_space") or "Keep the upper-left area dark and empty for title text."), "",
             f"IMAGE 2 ({grid}"]
    for i, sc in enumerate(scenes[:9], 1):
        lines.append(f"Panel {i}: {sc}.")
    lines += ["", f"IMAGE 3 ({grid}"]
    for i, sc in enumerate(scenes[9:], 1):
        lines.append(f"Panel {i}: {sc}.")
    lines += ["", "No text, letters, numbers, logos or watermarks anywhere. Make all three images in order: IMAGE 1, IMAGE 2, IMAGE 3."]
    return "\n".join(lines)


def art_one_image_prompt(ep, scenes):
    """保存1回で済む版（2026/12/5 ボス「2枚を一気に保存したい」）: 1枚の縦長の画像に、上に大きなサムネ・下に3x3の9コマ。"""
    thumb = ep.get("thumb_scene") or scenes[0]
    scenes = list(scenes)[:9]
    lines = ["Please create ONE single tall image (portrait, highest resolution you can) laid out like a storyboard sheet for one bedtime audiobook. "
             "Exactly the same art style, colors and characters everywhere.",
             f"Style: {STYLE}", "",
             "LAYOUT: a plain white background. At the TOP, one large wide 16:9 panel that spans the full width. "
             "BELOW it, a 3x3 grid of 9 smaller wide 16:9 panels (3 columns x 3 rows). "
             "Every panel is separated by thin plain white gaps. Nothing else on the sheet.", "",
             f"TOP panel (thumbnail): {thumb}. One main subject, large and clear, on the right half. Keep the upper-left area dark and empty."]
    for i, sc in enumerate(scenes, 1):
        lines.append(f"Grid panel {i}: {sc}.")
    lines += ["", "No text, letters, numbers, logos or watermarks anywhere."]
    return "\n".join(lines)


def art_prompts_md(ep, d=None):
    n = image_count(narration_minutes(d)) if d else 3
    n = max(n, len(ep.get("art_scenes") or []) + 1) if ep.get("art_all") else n
    scenes = (ep.get("art_scenes") or [ep["image_prompt"]])[:n - 1]
    out = [f"# {ep.get('title', '')} の絵（Geminiアプリにコピーして使う）", "",
           "## まとめて1回（これを1回貼るだけ。全部の絵が続けて出る）", "",
           "```", art_batch_prompt(ep, scenes), "```", "",
           ("これを1回貼るだけ。大きなサムネ1枚と9コマの絵2枚の3枚が出る（合計19枚分）。" if len(scenes) > 9 else "これを1回貼るだけ。大きなサムネ1枚と9コマの絵1枚の2枚が出る（合計10枚分）。") + "そのままチャットに貼ればOK（Claudeが切り分ける）。", "",
           "---", "以下は1枚ずつ作り直したいとき用。", "",
           f"全部で{n}枚（サムネ1枚＋本編の場面{n - 1}枚）。番号はいらない。チャットに送れば、Claude が絵を見てどれをサムネにするか・本編の順番を決める。", "",
           "## サムネ用", "", "```", art_prompt(ep.get("thumb_scene") or scenes[0], "thumb"), "```", ""]
    for sc in scenes:
        out += ["## 本編の場面", "", "```", art_prompt(sc), "```", ""]
    return "\n".join(out)


def owner_arts(d):
    """オーナーの絵: art.png / art1.png, art2.png ...（数字の順）。"""
    fs = [f for f in os.listdir(d) if re.fullmatch(r"art\d*\.(png|jpe?g)", f, re.I)]
    return [f"{d}/{f}" for f in sorted(fs, key=lambda f: int(re.sub(r"\D", "", f) or 0))]


def owner_file(d, stem):
    return next((f"{d}/{stem}.{e}" for e in ("png", "jpg", "jpeg") if os.path.exists(f"{d}/{stem}.{e}")), None)


def sea_video(img, audio, out, w, h):
    """最後の5分の海（2026/12/28 ボス「海の映像と波の音で終わる」）: 海の絵をゆっくり動かして映像にする。"""
    with wave.open(audio) as wv:
        dur = wv.getnframes() / wv.getframerate()
    W, H = int(w * 1.1) // 2 * 2, int(h * 1.1) // 2 * 2
    dx, dy = (W - w) // 2, (H - h) // 2
    sh("ffmpeg", "-loglevel", "error", "-y", "-loop", "1", "-framerate", "24", "-t", f"{dur:.2f}", "-i", img, "-i", audio,
       "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"crop={w}:{h}:x='{dx}+{dx - 6}*sin(2*PI*t/90)':y='{dy}+{dy - 4}*sin(2*PI*t/70)',"
              f"fade=t=in:st=0:d=3,fade=t=out:st={max(0, dur - 4):.2f}:d=4,format=yuv420p",
       "-r", "24", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-video_track_timescale", "90000",
       "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-t", f"{dur:.2f}", "-movflags", "+faststart", out)


def slideshow(imgs, audio, out, w, h, fade=2.0):
    """何枚かの絵を、ゆっくり暗転でつなぐ（寝る前なのでカットは静かに）。"""
    with wave.open(audio) as wv:
        dur = wv.getnframes() / wv.getframerate()
    # imgs は絵のリスト（均等に分ける）か、(絵, 秒) のリスト（最後の1枚は残りの時間）
    if imgs and isinstance(imgs[0], tuple):
        plan = [(im, sec) for im, sec in imgs[:-1]]
        plan.append((imgs[-1][0], max(1.0, dur - sum(sec for _, sec in plan))))
    else:
        plan = [(im, dur / len(imgs)) for im in imgs]
    parts = []
    for i, (im, seg) in enumerate(plan):
        part = f"{out}.seg{i}.mp4"
        sh("ffmpeg", "-loglevel", "error", "-y", "-loop", "1", "-framerate", "2", "-t", f"{seg:.2f}", "-i", im,
           "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                  f"fade=t=in:st=0:d={fade},fade=t=out:st={max(0, seg - fade):.2f}:d={fade},format=yuv420p",
           "-r", "2", "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "26", "-video_track_timescale", "90000", "-an", part)
        parts.append(part)
    concat(parts, out + ".v.mp4")
    sh("ffmpeg", "-loglevel", "error", "-y", "-i", out + ".v.mp4", "-i", audio, "-map", "0:v", "-map", "1:a",
       "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-t", f"{dur:.2f}",
       "-movflags", "+faststart", out)


def art_marks(ep, body):
    """絵を替える場所。[(絵の番号, body の何番目か)] を話の順に返す。言葉が台本に1つだけない、順番が逆、なら止める。"""
    want = [(i + 1, c) for i, c in enumerate(ep["art_chapters"])] + [(int(n), c) for n, c in ep.get("art_extra", [])]
    out = []
    for n, c in want:
        hit = [0] if c == "^" else [i for i, l in enumerate(body) if l and parse_line(l)[2].startswith(c)]   # "^"＝台本の1行目
        if len(hit) != 1:
            raise SystemExit(f"絵{n}を替える言葉が台本に{len(hit)}か所: {c}")
        out.append((n, hit[0]))
    main = [i for _, i in out[:len(ep["art_chapters"])]]
    if main != sorted(set(main)):
        raise SystemExit("絵の順番が話の順番と合っていない（art_chapters）")
    return sorted(out, key=lambda x: x[1])


def step_build(d, release=True):
    ep = json.load(open(f"{d}/episode.json"))
    if ep.get("publish", "") >= "2027-01-04":   # 2026/12/29 ボス「絶対忘れないプログラム」: 決まりを全部機械で確かめてから作る
        import preflight
        ng, _ = preflight.check(d)
        if ng:
            raise SystemExit("決まりを守れていないので作らない:\n" + "\n".join(ng))
    open(f"{d}/art_prompt.md", "w").write(art_prompts_md(ep, d))
    if os.path.exists(ART_OWNER) and not owner_arts(d):
        log("  オーナーの絵を待っている（art_prompt.md を見て作ってもらう）")
        return
    need = ("title", "intro", "ending_line", "image_prompt", "publish") if is_original(ep) else \
           ("author", "title", "intro", "ending_line", "image_prompt", "publish")
    for k in need:
        if not ep.get(k):
            raise SystemExit(f"episode.json に {k} がない")
    prev = previous_lines()
    for k in ("hook", "ending_line"):
        if ep.get(k) and ep[k] in prev:
            raise SystemExit(f"{k} が過去回（{prev[ep[k]]}）と同じ。作品ごとに書き分ける（量産型と見られないため）")
    slug = os.path.basename(d)
    out = f"build/{slug}"
    os.makedirs(out, exist_ok=True)
    body = read_script(d)
    author, title = author_label(ep), ep["title"]
    total_target = int(ep.get("total_min", TOTAL_SEC // 60)) * 60
    pat = ep.get("chapter_pattern") or (r"^.{1,10}めのおはなし。" if is_original(ep) else None)
    opening, ending = frame_lines(ep)
    for l in opening + ending:
        if len(l) > MAX_LINE:
            raise SystemExit(f"60字を超える: {l}")

    # 声
    log("VOICEVOX:", vv_wait(), "/ 辞書", apply_dict(), "語")
    t0 = time.time()
    pcm_open = synth_all(opening)
    body_off = []
    pcm_body = synth_all(body, offsets=body_off)
    pcm_end = synth_all(ending)
    if CLIPPED:
        log(f"音が割れそうで音量を下げた行 {len(CLIPPED)}: " + " / ".join(CLIPPED[:10]))
    if NOISY:
        log(f"⚠ 雑音が出ていそうな行 {len(NOISY)}: " + " / ".join(NOISY[:20]))
    with open(f"{d}/noise.md", "w") as g:
        g.write("# 雑音・音割れのチェック（声を作ったあとに自動）\n\n")
        g.write(f"音量を下げて作り直した行: {len(CLIPPED)}\n" + "".join(f"- {x}\n" for x in CLIPPED))
        g.write(f"\n雑音が出ていそうな行: {len(NOISY)}\n" + "".join(f"- {x}\n" for x in NOISY))
        g.write(f"\n急な上がりをならした行（雑音よけ）: {len(SMOOTHED)}\n" + "".join(f"- {x}\n" for x in SMOOTHED))
    log(f"声の合成 {time.time()-t0:.0f}秒")
    gap = silence(2.0)
    narr = pcm_open + gap + pcm_body + gap + pcm_end
    narr_sec = len(narr) / 2 / SR
    write_wav(f"{out}/narration_raw.wav", narr)
    loudnorm(f"{out}/narration_raw.wav", f"{out}/narration.wav", -20)
    t_body = (len(pcm_open) + len(gap)) / 2 / SR
    t_end = (len(pcm_open) + len(gap) + len(pcm_body) + len(gap)) / 2 / SR
    # 2026/12/18 ボス「朗読が終わってから長すぎるのは駄目。長くても10分以内」→ 波の音は5〜10分
    wave_sec = min(MAX_WAVE_SEC, max(MIN_WAVE_SEC, total_target - narr_sec))
    total = narr_sec + wave_sec
    half = round(total / 1800) / 2   # 30分きざみの時間（2.5 → 約2時間半）
    length = (f"約{int(half)}時間" + ("半" if half % 1 else "")) if total >= 5400 else f"約{round(total / 60)}分"
    chapters = []  # (秒, 見出し)
    if pat:
        for i, l in enumerate(body):
            if l and re.search(pat, l):
                name = re.sub(pat, "", l).strip("。 　") or l
                chapters.append((t_body + body_off[i] / 2 / SR, name))
    make_wave(f"{out}/wave_raw.wav", int(wave_sec) + 1, seed=sum(map(ord, slug)) % 1000)
    loudnorm(f"{out}/wave_raw.wav", f"{out}/wave.wav", -32)

    # 絵（Gemini が使えなければ無料の絵）
    art = f"{out}/art.png"
    owns = owner_arts(d)
    arts = [art]
    if owns:  # オーナーが自分で作った絵（何枚でも）を使う
        from PIL import Image
        arts = []
        for i, o in enumerate(owns):
            p = f"{out}/art_{i}.png"
            Image.open(o).convert("RGB").save(p)
            arts.append(p)
        art = arts[0]
        ep["_art"] = f"owner{len(arts)}"
    elif not make_art(ep["image_prompt"], art):
        fallback_art(art, 1920, 1080, seed=len(title))
        ep["_art"] = "fallback"
    sea = next((f"{ASSETS}/sea_owner.{e}" for e in ("png", "jpg") if os.path.exists(f"{ASSETS}/sea_owner.{e}")), f"{ASSETS}/sea.png")
    if not os.path.exists(sea):
        os.makedirs(ASSETS, exist_ok=True)
        if not make_art("A quiet moonlit sea at night, small gentle waves, moon reflection on the water, faraway horizon", sea):
            fallback_art(sea, 1920, 1080, seed=7)
    if ep.get("thumb_catch"):  # 2026/11/30 ボス: 文字の形は今までのまま、大きい文字を作品名ではなくキャッチにする（下に作品名）
        sub = f"{author}「{title}」" if ep.get("kind") != "original" else f"「{title}」"
        if ep.get("series"):  # 2026/12/28: サムネの下の行はシリーズ名（全部の回で同じ長さ・同じ位置）
            sub = ep["series"]
        thumbnail(owner_file(d, "thumb") or art, f"{out}/thumbnail.png", ep["thumb_catch"], sub,
                  avoid=ep.get("thumb_avoid"), strict=True, fixed=ep.get("thumb_size"), light=ep.get("thumb_light", False))
        short_thumb(owner_file(d, "thumb") or art, f"{out}/short_thumb.png", ep["thumb_catch"], sub,
                    length=length, focus=short_focus(ep), light=ep.get("thumb_light", False), fixed=ep.get("thumb_size"))
    else:
        thumbnail(owner_file(d, "thumb") or art, f"{out}/thumbnail.png", title, author)
        short_thumb(owner_file(d, "thumb") or art, f"{out}/short_thumb.png", title, author,
                    length=length, focus=ep.get("short_focus", 0.5))
    if ep.get("thumb_catch"):   # 2027/1/1: 動画の画面も縦長のサムネと同じにする（YouTubeが画面のほうを出しても、文字が切れない）
        check_short_thumb(ep)
        shutil.copy(f"{out}/short_thumb.png", f"{out}/short.png")
    else:
        short_frame(owner_file(d, "short") or owner_file(d, "thumb") or art, f"{out}/short.png", title, author, tall=bool(owner_file(d, "short")), length=length)

    # 本編 = オープニング（語り手の絵）→ 朗読（作品の絵を順に）→ エンディング（語り手の絵）→ 波の音（海の絵）
    narrator = next((f"{ASSETS}/narrator.{e}" for e in ("png", "jpg") if os.path.exists(f"{ASSETS}/narrator.{e}")), None)
    plan = []
    if narrator:
        plan.append((narrator, t_body))
    start0 = t_body if narrator else 0
    ac = ep.get("art_chapters")  # 例 [1,4,7,10,14]＝絵1は1話から、絵2は4話から…（章の切れ目で絵を替える）
    if ac and len(ac) == len(arts) and all(isinstance(c, str) for c in ac):
        # 2027年の回（見出しなし）: 台本の行の頭の言葉で絵を替える。art_extra＝同じ絵をもう一度使う場所 [[絵の番号, 行の頭の言葉]]（2026/12/29）
        marks = art_marks(ep, body)
        starts = [start0] + [t_body + body_off[i] / 2 / SR for _, i in marks[1:]]
        plan += [(arts[n - 1], (starts[k + 1] if k + 1 < len(starts) else t_end) - starts[k]) for k, (n, _) in enumerate(marks)]
    elif ac and len(ac) == len(arts) and chapters and all(1 <= c < len(chapters) + 1 for c in ac):
        # 1.5 のような小数＝その話の途中から（1つの話に絵を2枚使うとき・2026/12/5）
        def ch_at(c):
            i, f = int(c), c - int(c)
            a = chapters[i - 1][0]
            b = chapters[i][0] if i < len(chapters) else t_end
            return a + f * (b - a)
        starts = [start0] + [ch_at(c) for c in ac[1:]]
        plan += [(a, (starts[i + 1] if i + 1 < len(starts) else t_end) - starts[i]) for i, a in enumerate(arts)]
    else:
        starts = [start0 + i * (t_end - start0) / len(arts) for i in range(len(arts))]
        plan += [(a, (t_end - start0) / len(arts)) for a in arts]
    ep["_art_times"] = [hms(t) for t in starts]
    log("絵の切り替え:", ep["_art_times"])
    if narrator:
        plan.append((narrator, 0))
    if len(plan) > 1:
        slideshow(plan, f"{out}/narration.wav", f"{out}/part1.mp4", 1920, 1080)
    else:
        still_video(art, f"{out}/narration.wav", f"{out}/part1.mp4", 1920, 1080)
    sea_video(sea, f"{out}/wave.wav", f"{out}/part2.mp4", 1920, 1080)
    concat([f"{out}/part1.mp4", f"{out}/part2.mp4"], f"{out}/main.mp4")

    # ショート = 本文のはじめ約45秒
    s0 = int(t_body * SR) * 2
    s1 = s0 + int(45 * SR) * 2
    with wave.open(f"{out}/narration.wav") as wv:
        narr_n = wv.readframes(wv.getnframes())
    write_wav(f"{out}/short.wav", narr_n[s0:s1])
    sh("ffmpeg", "-loglevel", "error", "-y", "-i", f"{out}/short.wav", "-af", "afade=t=in:d=0.5,afade=t=out:st=41:d=4", f"{out}/short_f.wav")
    still_video(f"{out}/short.png", f"{out}/short_f.wav", f"{out}/short.mp4", 1080, 1920)

    # 説明文など
    if chapters:
        chap = ["▼チャプター", "0:00 オープニング"] + [f"{hms(t)} {n}" for t, n in chapters] + \
               [f"{hms(t_end)} エンディング", f"{hms(narr_sec)} 波の音"]
    else:
        chap = ["▼チャプター", "0:00 オープニング", f"{hms(t_body)} 本編「{title}」", f"{hms(t_end)} エンディング", f"{hms(narr_sec)} 波の音"]
    if is_original(ep):
        tags = ep.get("tags") or [title, "朗読", "オリジナル", "寝る前のおはなし", "睡眠導入", "寝落ち", "読み聞かせ", "波の音", "睡眠用", "寝る前", "癒し", "作業用"]
        yt_title = f"【朗読】{title}｜寝落ち書房オリジナル｜寝る前に聞くおはなし｜睡眠用・波の音つき"
        if len(yt_title) > 100:
            yt_title = f"【朗読】{title}｜寝落ち書房オリジナル｜睡眠用"
        credit = ["作：寝落ち書房（オリジナル作品）", f"音声：{credit_names(body)}"]
        first = f"寝落ち書房のオリジナルのおはなし「{title}」を朗読でお届けします。"
        tag_line = "#朗読 #睡眠導入 #寝る前のおはなし"
        short_title = f"{title}｜寝る前のおはなし｜朗読 #shorts"
        short_credit = "作：寝落ち書房（オリジナル）／音声：" + credit_names(body)
        short_lead = f"寝落ち書房のオリジナル「{title}」のはじまりを少しだけ。"
    else:
        tags = ep.get("tags") or [author, title, "朗読", "名作朗読", "睡眠導入", "寝落ち", "読み聞かせ", "青空文庫", "波の音", "睡眠用", "寝る前", "作業用"]
        yt_title = f"【朗読】{title}｜{author}｜寝る前に聞く名作｜睡眠用・波の音つき"
        if len(yt_title) > 100:
            yt_title = f"【朗読】{title}｜{author}｜睡眠用"
        credit = [f"作品：{author}「{title}」", "出典：青空文庫", f"音声：{credit_names(body)}"]
        first = f"{author}の「{title}」を朗読でお届けします。"
        tag_line = "#朗読 #睡眠導入 #" + re.sub(r"\s", "", author)
        short_title = f"{title}（{author}）を寝る前に｜朗読 #shorts"
        short_credit = "出典：青空文庫／音声：" + credit_names(body)
        short_lead = f"{author}「{title}」のはじまりを少しだけ。"
    if ep.get("short_title"):   # 感動フック型の題名（2026/11/30 分析で伸びた型）
        short_title = ep["short_title"]
    if ep.get("yt_title"):
        yt_title = ep["yt_title"]
    desc = "\n".join([first, ep["intro"], "",
        "目を閉じて、そのまま眠ってしまっても大丈夫です。朗読のあとは、波の音がしばらくつづきます。", ""] +
        chap + [""] + credit + ["", tag_line])
    publish = ep["publish"]
    publish_at = ep.get("publish_at", "")
    pdate = publish_at[:10] if publish_at else publish
    ptime = ep.get("publish_time", "20:00")            # 本編の公開時刻（2026/11/23 回ごとに変えられるようにした）
    short_at = ep.get("short_at", "本編の3日後 20:00")   # 例 "2026-11-26 20:00"
    upload = ["# アップロード用（コピペ）", "",
              f"## 本編（{pdate} {ptime} に公開予約）", "",
              "### タイトル", "", yt_title, "", "### 説明", "", "```", desc, "```", "", "### タグ", "", ", ".join(tags), "",
              "### 設定（上から順に）", "",
              "- サムネイル: リリースの thumbnail.png",
              "- 再生リスト: 「寝る前に聞く名作朗読」（なければ作る）",
              "- 視聴者: いいえ、子ども向けではありません",
              "- 年齢制限: なし",
              "- 有料プロモーション: なし",
              "- 改変されたコンテンツ: いいえ（実在の人に似せた声・映像ではない朗読のため）",
              "- 言語: 日本語／字幕の認定: なし",
              "- カテゴリ: エンターテイメント",
              "- コメント: オン（不適切な可能性があるコメントは保留）",
              "- 終了画面: 最後の20秒に「登録ボタン」＋「最新のアップロード」（波の音の部分なので、朗読にはかぶらない）",
              "- カード: なし",
              f"- 公開: スケジュールを設定 → {pdate} {ptime}", "",
              f"## ショート（{short_at} に公開予約）", "", "### タイトル", "", short_title, "", "### 説明", "", "```",
              f"{short_lead}続きは本編（{length}・波の音つき）で。", "", short_credit, "```", "",
              "### 設定", "",
              "- **関連動画: 本編を選ぶ**（本編が公開されてから選べる。本編の公開日の夜〜翌朝にショートを開いて設定）",
              "- 視聴者: 子ども向けではない／改変されたコンテンツ: いいえ",
              "- 再生リスト: 本編と同じ", "",
              f"長さ: 本編 {hms(total)}（朗読 {hms(narr_sec)}＋波の音）／ショート 45秒",
              "絵の切り替え（本編の時刻）: " + " / ".join(f"絵{i+1} {t}" for i, t in enumerate(ep.get("_art_times", []))),
              "絵: " + ("オーナーの絵 " + ep["_art"][5:] + "枚" if str(ep.get("_art", "")).startswith("owner")
                       else {"fallback": "無料の夜空の絵（画像AIが使えなかった）"}.get(ep.get("_art"), "画像AI"))]
    open(f"{d}/upload.md", "w").write("\n".join(upload) + "\n")
    json.dump({"title": yt_title, "description": desc, "tags": tags, "short_title": short_title,
               "publish": publish, "total_sec": round(total), "narration_sec": round(narr_sec),
               "kind": ep.get("kind", "aozora"),
               "short_description": f"{short_lead}続きは本編（{length}・波の音つき）で。\n\n{short_credit}",
               "short_at": ep.get("short_at", ""), "chapters": [[round(t), n] for t, n in chapters]},
              open(f"{d}/upload.json", "w"), ensure_ascii=False, indent=1)

    done = {"built": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "files": ["main.mp4", "short.mp4", "thumbnail.png", "short_thumb.png"],
            "total": hms(total), "art": ep.get("_art", "gemini"),
            "yomi": script_hash(d)}  # どの読み（台本＋辞書）で作ったか。あとで辞書が増えた回を見つけるため
    if release:
        tag = f"neochi-{slug}"
        files = [f"{out}/main.mp4", f"{out}/short.mp4", f"{out}/thumbnail.png", f"{out}/short_thumb.png"]
        subprocess.run(["gh", "release", "delete", tag, "-y", "--cleanup-tag"], check=False)
        sh("gh", "release", "create", tag, *files, "--title", f"寝落ち書房 {title}（{publish}公開分）", "--notes-file", f"{d}/upload.md")
        done["release"] = subprocess.run(["gh", "release", "view", tag, "--json", "url", "-q", ".url"],
                                         capture_output=True, text=True).stdout.strip()
    json.dump(done, open(f"{d}/done.json", "w"), ensure_ascii=False, indent=1)
    log("できた:", done)


def step_compile(d, release=True):
    """まとめ版（約6時間・2026/12/28 ボス）: 3話の本編から、各話のオープニングとエンディングと途中の海を抜いて、1本につなぐ。
    episode.json: kind "compile"・parts（回のフォルダ名3つ）・bridges（話と話のあいだの一言。省略可）。
    3話の動画（リリースの main.mp4）ができていないうちは待つ。"""
    import preflight
    ep = json.load(open(f"{d}/episode.json"))
    parts = ep["parts"]
    wait = [p for p in parts if not os.path.exists(f"{ROOT}/{p}/done.json")]
    if wait:
        log("  まとめ版: まだできていない話を待っている", wait); return False
    ng, _ = preflight.check(d)
    if ng:
        raise SystemExit("決まりを守れていないので作らない:\n" + "\n".join(ng))
    if not os.path.exists(f"{d}/yomi_ok") or open(f"{d}/yomi_ok").read().strip() != compile_hash(ep):
        log("  まとめ版: 読みの確認（yomi_ok）を待っている"); return False
    slug, title = os.path.basename(d), ep["title"]
    out = f"build/{slug}"
    os.makedirs(out, exist_ok=True)
    opening, ending = frame_lines(ep)
    log("VOICEVOX:", vv_wait(), "/ 辞書", apply_dict(), "語")
    if ep.get("voice_style"):   # つなぐ話が前の声（ささやき）で作ってある回は、あいだの声もそろえる（1/4 新年まとめ）
        VOICES["narrator"] = (VOICES["narrator"][0], ep["voice_style"]); _SPK.clear()
    bridges = ep.get("bridges") or [None] * (len(parts) - 1)
    voice = lambda name, lines: (write_wav(f"{out}/{name}_raw.wav", synth_all(lines) + silence(2.5)),
                                 loudnorm(f"{out}/{name}_raw.wav", f"{out}/{name}.wav", -20))
    narrator = next(f"{ASSETS}/narrator.{e}" for e in ("png", "jpg") if os.path.exists(f"{ASSETS}/narrator.{e}"))
    sea = next(f for f in (f"{ASSETS}/sea_owner.png", f"{ASSETS}/sea_owner.jpg", f"{ASSETS}/sea.png") if os.path.exists(f))
    dur = lambda f: float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", f],
                                         capture_output=True, text=True, check=True).stdout)
    segs, chapters, t = [], [], 0.0
    def add(f, name=None):
        nonlocal t
        if name:
            chapters.append((t, name))
        segs.append(f); t += dur(f)
    voice("open", opening); slideshow([narrator], f"{out}/open.wav", f"{out}/open.mp4", 1920, 1080)
    add(f"{out}/open.mp4", "オープニング")
    for i, p in enumerate(parts):
        up = open(f"{ROOT}/{p}/upload.md").read()
        sec = lambda s: sum(int(x) * 60 ** k for k, x in enumerate(reversed(s.split(":"))))
        m = re.search(r"^([\d:]+) 本編「", up, re.M) or re.search(r"^[\d:]+ オープニング\n([\d:]+) ", up, re.M)   # 見出しのある前の回（1/1〜1/3）は、オープニングの次の章から
        a = sec(m[1]); b = sec(re.search(r"^([\d:]+) エンディング$", up, re.M)[1])
        os.makedirs(f"{out}/p{i}", exist_ok=True)
        sh("gh", "release", "download", f"neochi-{p}", "-p", "main.mp4", "-D", f"{out}/p{i}", "--clobber")
        L = b - a   # 本文の前とうしろに2秒ずつ間があるので、秒の切り捨てでも声は切れない
        sh("ffmpeg", "-loglevel", "error", "-y", "-ss", str(a), "-i", f"{out}/p{i}/main.mp4", "-t", str(L),
           "-vf", f"fps=2,fade=t=in:st=0:d=2,fade=t=out:st={L - 2}:d=2,format=yuv420p", "-af", f"afade=t=in:d=0.3,afade=t=out:st={L - 0.5}:d=0.5",
           "-r", "2", "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "26", "-video_track_timescale", "90000",
           "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", f"{out}/body{i}.mp4")
        os.remove(f"{out}/p{i}/main.mp4")
        add(f"{out}/body{i}.mp4", json.load(open(f"{ROOT}/{p}/episode.json"))["title"])
        if i < len(parts) - 1 and bridges[i]:
            voice(f"br{i}", [bridges[i]]); slideshow([narrator], f"{out}/br{i}.wav", f"{out}/br{i}.mp4", 1920, 1080)
            add(f"{out}/br{i}.mp4")
    voice("end", ending); slideshow([narrator], f"{out}/end.wav", f"{out}/end.mp4", 1920, 1080)
    add(f"{out}/end.mp4", "エンディング")
    narr_sec = t
    make_wave(f"{out}/wave_raw.wav", MIN_WAVE_SEC + 1, seed=sum(map(ord, slug)) % 1000)
    loudnorm(f"{out}/wave_raw.wav", f"{out}/wave.wav", -32)
    sea_video(sea, f"{out}/wave.wav", f"{out}/sea.mp4", 1920, 1080)
    add(f"{out}/sea.mp4", "波の音")
    concat(segs, f"{out}/main.mp4")
    total = dur(f"{out}/main.mp4")
    if abs(total - t) > 5:
        raise SystemExit(f"つないだ長さが合わない（{total:.0f}秒／{t:.0f}秒）")
    length = f"約{round(total / 3600)}時間"
    thumb = owner_file(d, "thumb")
    thumbnail(thumb, f"{out}/thumbnail.png", ep["thumb_catch"], ep["series"], avoid=ep.get("thumb_avoid"), strict=True, fixed=ep.get("thumb_size"))
    chap = ["▼チャプター"] + [f"{hms(s)} {n}" for s, n in chapters]
    lines = [l for p in parts for l in read_script(f"{ROOT}/{p}")]
    desc = "\n".join([ep["intro"], "", "目を閉じて、そのまま眠ってしまっても大丈夫です。朗読のあとは、波の音がしばらくつづきます。", ""] + chap +
                     ["", "作：寝落ち書房（オリジナル作品）", f"音声：{credit_names(lines)}", "", "#朗読 #睡眠導入 #寝る前のおはなし"])
    open(f"{d}/upload.md", "w").write(f"# まとめ版（{ep['publish_at']} に公開予約・ショートなし）\n\n## タイトル\n\n{ep['yt_title']}\n\n## 説明\n\n```\n{desc}\n```\n\n"
                                      f"長さ: {hms(total)}（{length}）\n")
    json.dump({"title": ep["yt_title"], "description": desc, "tags": ep["tags"], "publish": ep["publish"], "total_sec": round(total),
               "narration_sec": round(narr_sec), "kind": "compile", "chapters": [[round(s), n] for s, n in chapters]},
              open(f"{d}/upload.json", "w"), ensure_ascii=False, indent=1)
    done = {"built": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "files": ["main.mp4", "thumbnail.png"], "total": hms(total)}
    if release:
        tag = f"neochi-{slug}"
        subprocess.run(["gh", "release", "delete", tag, "-y", "--cleanup-tag"], check=False)
        sh("gh", "release", "create", tag, f"{out}/main.mp4", f"{out}/thumbnail.png", "--title", f"寝落ち書房 {title}（{ep['publish']}公開分）", "--notes-file", f"{d}/upload.md")
    json.dump(done, open(f"{d}/done.json", "w"), ensure_ascii=False, indent=1)
    return True


def sample():
    """試し聞き: youtube/neochi/samples/<名前>.txt（1行1文）を、本番と同じ声・同じ直しで mp3 にする（<名前>.mp3）。
    すでに mp3 があって txt より新しいものは作らない。"""
    log("VOICEVOX:", vv_wait(), "/ 辞書", apply_dict(), "語")
    d = "youtube/neochi/samples"
    for f in sorted(f"{d}/{n}" for n in os.listdir(d) if n.endswith(".txt")):
        mp3, hf = f[:-4] + ".mp3", f[:-4] + ".hash"
        if os.path.exists(mp3) and os.path.exists(hf) and open(hf).read() == hashlib_of(f):
            continue
        lines = [l.strip() for l in open(f, encoding="utf-8").read().split("\n")]
        CLIPPED.clear(); NOISY.clear(); SMOOTHED.clear()
        pcm = synth_all([l or None for l in lines])
        wav = f[:-4] + ".wav"
        write_wav(wav, pcm)
        sh("ffmpeg", "-loglevel", "error", "-y", "-i", wav, "-b:a", "128k", mp3)
        os.remove(wav)
        open(f[:-4] + ".hash", "w").write(hashlib_of(f))
        with open(f[:-4] + ".log", "w", encoding="utf-8") as g:
            g.write("音量を下げて作り直した行: " + (" / ".join(CLIPPED) or "なし") + "\n")
            g.write("雑音が出ていそうな行: " + (" / ".join(NOISY) or "なし") + "\n")
            for l in lines:
                if l:
                    g.write(f"{l}\n  → {kana(l)}\n")
        log("試し聞き:", mp3, "作り直した行", len(CLIPPED))


def hashlib_of(f):
    import hashlib
    return hashlib.sha1(open(f, "rb").read() + PROC.encode()).hexdigest()[:12]


def auto():
    if not os.path.isdir(ROOT):
        return
    built, more = 0, False
    def when(name):  # 公開が早い回から組み立てる
        try:
            return json.load(open(f"{ROOT}/{name}/episode.json")).get("publish_at") or "9999"
        except Exception:
            return "9999"
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.gmtime(time.time() + 9 * 3600))
    def late(name):  # 2026/12/18 公開済みの回の作り直し（replace_main）は、予約中の回のあとにまわす
        return os.path.exists(f"{ROOT}/{name}/replace_main") and when(name) < now_iso
    for name in sorted(os.listdir(ROOT), key=lambda n: (late(n), when(n), n)):
        d = f"{ROOT}/{name}"
        try:
            if os.path.exists(f"{d}/request.json") and not os.path.exists(f"{d}/source.txt"):
                log("== 本文を取る:", name); step_fetch(d)
            if os.path.exists(f"{d}/episode.json") and not os.path.exists(f"{d}/done.json") and json.load(open(f"{d}/episode.json")).get("kind") == "compile":
                if built >= 1:
                    more = more or all(os.path.exists(f"{ROOT}/{p}/done.json") for p in json.load(open(f"{d}/episode.json"))["parts"]); continue
                if os.path.exists(f"{d}/thumb_ok"):
                    log("== まとめ版:", name); built += 1 if step_compile(d) else 0
                continue
            if os.path.exists(f"{d}/episode.json") and os.path.exists(f"{d}/script.txt") and not os.path.exists(f"{d}/done.json"):
                if not yomi_checked(d):
                    y = f"{d}/yomi.md"
                    if not os.path.exists(y) or f"hash: {script_hash(d)}" not in open(y).read():
                        log("== 読みのチェック表を作る:", name); step_yomi(d)
                    else:
                        log("== 読みのチェック待ち:", name)
                    continue
                if built >= 1:  # 1回の実行で組み立てるのは1本だけ。終わったら保存→予約投稿→次の回は自分でもう一度動く（2026/12/5）
                    more = True; continue
                log("== 組み立て:", name); step_build(d); built += 1
        except SystemExit as e:
            log("!! 止めた:", name, e)
            open(f"{d}/error.md", "w").write(f"# 止まった理由\n\n{e}\n")
    if os.environ.get("GITHUB_OUTPUT"):
        open(os.environ["GITHUB_OUTPUT"], "a").write(f"more={'true' if more else 'false'}\n")


def compile_lines(ep):
    o, e = frame_lines(ep)
    return [l for l in o + (ep.get("bridges") or []) + e if l]


def compile_hash(ep):
    import hashlib
    ls = compile_lines(ep); body = "".join(ls)
    used = [w for w in json.load(open(DICT)) if w["surface"] in body]
    return hashlib.sha1((PROC + body + json.dumps(used, ensure_ascii=False, sort_keys=True)).encode()).hexdigest()[:12]


def yomi():
    """読みのチェック表だけを作る（組み立て中でも待たずに動く。yomi.yml・2026/12/29）。"""
    for name in sorted(os.listdir(ROOT)):
        d = f"{ROOT}/{name}"
        if os.path.exists(f"{d}/episode.json") and json.load(open(f"{d}/episode.json")).get("kind") == "compile":
            ep = json.load(open(f"{d}/episode.json")); h = compile_hash(ep)
            if not os.path.exists(f"{d}/done.json") and not (os.path.exists(f"{d}/yomi.md") and f"hash: {h}" in open(f"{d}/yomi.md").read()):
                log("== まとめ版の読みの表:", name, vv_wait(), apply_dict())
                open(f"{d}/yomi.md", "w").write(f"# 読みのチェック（{ep['title']}）\n\nhash: {h}\n\n" +
                                                "".join(f"{i}. {l}\n   → {kana(l)}\n" for i, l in enumerate(compile_lines(ep), 1)))
            continue
        if not (os.path.exists(f"{d}/episode.json") and os.path.exists(f"{d}/script.txt")) or os.path.exists(f"{d}/done.json"):
            continue
        y = f"{d}/yomi.md"
        if yomi_checked(d) or (os.path.exists(y) and f"hash: {script_hash(d)}" in open(y).read()):
            continue
        log("== 読みのチェック表を作る:", name); step_yomi(d)


def selftest():
    """声・Gemini・リリースなしで、絵と動画の組み立てだけ試す。"""
    out = "build/selftest"
    os.makedirs(out, exist_ok=True)
    fallback_art(f"{out}/art.png", 1920, 1080, seed=3)
    thumbnail(f"{out}/art.png", f"{out}/thumbnail.png", "手袋を買いに", "新美南吉")
    short_frame(f"{out}/art.png", f"{out}/short.png", "手袋を買いに", "新美南吉")
    write_wav(f"{out}/narr.wav", silence(5))
    make_wave(f"{out}/wave.wav", 20)
    still_video(f"{out}/art.png", f"{out}/narr.wav", f"{out}/p1.mp4", 1920, 1080)
    still_video(f"{out}/art.png", f"{out}/wave.wav", f"{out}/p2.mp4", 1920, 1080)
    concat([f"{out}/p1.mp4", f"{out}/p2.mp4"], f"{out}/main.mp4")
    print(split_lines("　むかし、ある冬のこと、寒い寒い冬が北方から、狐の親子の棲んでいる森へもやって来ました。\n\n「お母ちゃん、眼に何か刺さった、ぬいて頂戴早く早く」と言いました。"))


if __name__ == "__main__":
    {"auto": auto, "selftest": selftest, "yomi": yomi, "sample": sample}[sys.argv[1]]()
