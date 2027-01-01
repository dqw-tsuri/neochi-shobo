"""寝落ち書房：組み立ての前に、ボスの決まりを全部機械で確かめる（2026/12/29 ボス「絶対忘れないプログラムしとけ」）。

1つでも NG があると組み立ては止まる（neochi.py の step_build が最初に呼ぶ）。
手元では  python3 scripts/preflight.py youtube/neochi/episodes/<回>  で一覧が出る。
決まりを足すときは、ここに1つずつ書き足す（人の記憶にたよらない）。
"""
import datetime as dt
import json
import os
import re
import sys

NEW_RULES_FROM = "2027-01-04"   # 2027年の決まり（2時間・最後の5分は海・ショートは3日後）が効く最初の回


# 前に見つけた読みまちがい（yomi.md のカナの形）。見つけたらここに足す
BAD_KANA = ["ハク'ジン", "ナナ'ヒャク", "ムナシ'", "ダレ'モワ", "アマリ'シュ", "アシデワ/イッテ", "マイニチワ'/シッテ", "モグ/ト'グチ", "コロ/トコロ'ガ", "マタト'/ナリ'", "ツマサキデアル'", "ワ'/ア'イ", "ト'ムネ", "フトンニワ'/", "ブウトウ", "カヨッテ", "ヒョオニ", "ゲ'ンッテ", "ニワ'/イッテ", "ヒト'アシ", "コクイ'メ", "キュウ'ガン", "タイジュウノ'", "/ト'ノ/", "モモショク", "ヨ'ル/カゼ", "ハオリマセ'ン", "/ハオ'ル", "/ハオラ'ン", "オッ'カ/アノ", "レエトオ'", "シンガリガ'", "シンガリワ'", "メエチノ'", "サンドオ", "シタガエ'", "ヨ'ドミ", "/ジンガイ'", "コ'オタイ", "セ'エソク", "カ'ク/ゴ", "ハンブ'ン/コ'", "プハ'/アト", "シモ/ウタ'", "オオキ/ナ'オ", "タ/ゾ'ウ、", "タ/ゾ'ウ\n", "ジャ'/ゾ'ウ", "タケ'/セン", "コギ'シュ", "ガ'ンワ", "イチサト", "トクガワ'ケ", "モト'チュウ", "サン'カワ", "ナ'/ナ'ツ", "ギ'/イ'", "オッ'カ/ア", "ニワ/イッテ", "ツワ'/イッテ", "ブワ/イッテ", "モ'ツ/カナイ", "リ'/レ'ン",
            "シモ'/ウ", "シモ/ウ", "バカシャ", "クリイムショク", "ナ'オ/ヒサマ", "ゲンサン", "ス'マン/ガ", "チラ'ンシ", "ツ'イ/ト'", "キ'ノ/サツ",
            "テンイタ", "イイ'テン", "ガワワ", "オリ'ッテ", "ニツマ'", "ニツマ", "フ'シワ", "ハコオ'デ", "ツ'/ナ'オ/", "ガクノ'/ア'セ", "ミドリショク", "イロショク",
            "リ/トワレ", "ヤキ'/ソコ", "ジュウブンダケ", "ジュウブンホド", "ジュウブ'ン/ハ'ヤク", "カ'クオ/マガ", "モ'オ/イッコオ", "イイ'ジン", "イッコオダケ", "イッコオメ", "ホジョ'ワ", "チュ'ウカラ", "シル'ノニ", "カラ'/ガタ'イ", "クツ/シタ'", "/ニブン'", "ジャ'/マ'シ", "クチオエノ", "サクラショク", "ツギハ", "ナイ/デオク", "タ'ダ/イ'マ", "ジ'コク/ヒョ", "オ'ンサ", "ナタ/ナ'", "ダ'/モ'ン", "オオショク", "サン'モオ", "ジンガイ", "エ'ンガ/ワ'", "コシケ", "レ'ンジ/ハイ", "シンパイ'/ハイ", "ニワ/イッテ", "ニワ/イル", "ニワ'/イル", "ワ'/イルク", "ダ'イ/キク"]


SHORT_OK_FROM = "2027-02-13"   # この日より後の回は、ショートのサムネのOK（short_ok）を本編のOKと別に取る


def short_key(d):
    """ショートのサムネの中身の印。絵・言葉・位置を変えると変わる（前のOKを使い回せない）。"""
    import hashlib
    ep = json.load(open(f"{d}/episode.json"))
    f = next(f"{d}/thumb.{e}" for e in ("jpg", "png") if os.path.exists(f"{d}/thumb.{e}"))
    v = [ep.get(k) for k in ("thumb_catch", "series", "thumb_size", "thumb_avoid", "short_focus", "thumb_light")]
    return hashlib.sha1(open(f, "rb").read() + json.dumps(v, ensure_ascii=False).encode()).hexdigest()[:16]


def check(d):
    ng, ok = [], []

    def need(cond, msg):
        (ok if cond else ng).append(msg)

    ep = json.load(open(f"{d}/episode.json"))
    new = ep.get("publish", "") >= NEW_RULES_FROM

    # 2027/1/1 ボス「一度指示した内容を忘れるな」: 決まっていないことを残したまま進めない
    oi = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "youtube/neochi/open_items.json")
    left = [x.get("what") for x in json.load(open(oi))["items"]]
    need(not left, f"ボスに決めてもらっていないことが残っていない {left}")

    if ep.get("kind") == "compile":   # まとめ版（3話をつなぐ・ショートなし）
        need(len(ep.get("parts", [])) == 3, "まとめ版は3話ぶん")
        for p in ep.get("parts", []):
            need(os.path.exists(f"{os.path.dirname(d.rstrip('/'))}/{p}/episode.json"), f"{p} の回がある")
        need(ep.get("publish_at", "").endswith("T20:00:00+09:00"), "本編は20:00公開")
        need(ep.get("thumb_size") == 88 and bool(ep.get("thumb_catch")) and bool(ep.get("thumb_avoid")), "サムネの大きさ88・キャッチ・顔の場所がある")
        need(bool(ep.get("series")), "シリーズ名がある")
        need(any(os.path.exists(f"{d}/thumb.{e}") for e in ("jpg", "png")), "サムネの絵がある")
        need(os.path.exists(f"{d}/thumb_ok"), "サムネをボスに見せてOKをもらった（thumb_ok）")
        for k in ("title", "intro", "hook", "question", "ending_line", "yt_title", "tags"):
            need(bool(ep.get(k)), f"episode.json に {k} がある")
        need(len(ep.get("yt_title", "")) <= 100, "YouTubeの題名は100字以内")
        return ng, ok

    # --- 台本 ---
    sp = f"{d}/script.txt"
    need(os.path.exists(sp), "script.txt がある")
    lines = [l.rstrip("\n") for l in open(sp)] if os.path.exists(sp) else []
    body = [l.strip() for l in lines if l.strip()]
    text = "".join(re.sub(r"^(〔(男|静|緊|哀|余|嬉|驚)〕)+", "", l) for l in body)

    hedge = [l for l in body if re.search(r"(と|とも)(言われ|いわれ|伝えられ|つたえられ)|諸説", l)]
    need(not hedge, f"「〜と言われていた／伝えられています／諸説」がない {hedge[:2]}")
    head = [l for l in body if re.fullmatch(r".{0,14}(めのおはなし|第[一二三四五六七八九十0-9]+[話章幕部]|おわりのおはなし|最終話|プロローグ|エピローグ).{0,14}[。]?", l)]
    need(not head, f"「第一話」「〇〇めのおはなし」などの見出しがない {head[:2]}")
    long_ = [l for l in body if len(re.sub(r"^(〔(男|静|緊|哀|余|嬉|驚)〕)+", "", l)) > 150]
    need(not long_, f"1行150字以内 {long_[:1]}")
    cut = [l for l in body if not re.search(r"[。！？」』…）]$", l)]
    need(not cut, f"1行＝1文（文の途中で行を切っていない） {cut[:3]}")
    man = [l for l in body if re.search(r"〔", re.sub(r"^(〔(男|静|緊|哀|余|嬉|驚)〕)+", "", l))]
    need(not man, f"〔男〕〔静〕などの印は行の頭だけ・決まった印だけ {man[:1]}")
    # 2026/12/29 ボス: ひらがなを「ー」でのばす（なーにー・ただいまー）と雑音が出る → 「なあに」「ただいま」と書く。カタカナ語（カレー）はよい
    nobashi = [l for l in body if re.search(r"[ぁ-ゖ]ー", l)]
    need(not nobashi, f"ひらがなを「ー」でのばしていない（なーにー→なあに） {nobashi[:2]}")
    # 2026/12/29 読みの確認で見つけた、VOICEVOX が読みまちがえる書き方（右の書き方に直す。見つけたらここに足す）
    traps = {r"いちばん上": "いちばんうえ", r"裏と表|表(に出|へ出)": "おもて", r"黄色(の|く)|まっ黄色": "きいろ", r"二十歳": "はたち",
             r"白髪": "しらが", r"どの封筒": "封筒には、どれも", r"(が|は|も)空に|空になっ": "からに", r"[^ばひ]はね、": "は、", r"包み紙": "つつみがみ",
             r"いい色|きょうのはいい": "きれいな色", r"一そう": "ひとつ", r"お昼(まえ|休み)": "昼まえ・昼休み", r"を抱く": "だっこする",
             r"魚の札|木の札|壁の札": "ふだ", r"雪が降": "ふ（り）", r"生の(まま|魚|野菜)": "なまの", r"日曜日の丸": "丸のついた日曜日", r"角が(すっかり|とれ)": "かど",
             r"どの家": "家は、どれも",
             r"(?<!り)角(を|から|で)": "まがりかど", r"(?<![一二三四五六七八九時])十分": "じゅっぷん（時間）・じゅうぶん（足りる）"}
    hit = [(l[:24], v) for l in body for k, v in traps.items() if re.search(k, l)]
    if new:
        need(not hit, f"読みまちがえやすい書き方がない {hit[:4]}")
    need("〓" not in text, "外字の目印（〓）がない")
    need("**" not in text and "#" not in text, "記号（** や #）がない")
    if new and ep.get("total_min", 60) >= 110:
        chars = len(re.sub(r"\s", "", text))
        # 2026/12/29 1/5の回の実測（ノーマルの声・19,459字・833行＝朗読92分24秒）で合わせ直した。前の式はささやきの声の速さで、10分も長く出ていた
        est = 0.00436 * chars + 0.0083 * len(body) + 5.7
        need(110 <= est <= 125, f"長さの見込み {est:.0f}分（{chars}字）が2時間に合う（110〜125分）")

    # --- 読みの確認 ---
    if os.path.exists(f"{d}/yomi.md"):
        sys.path.insert(0, os.path.dirname(__file__))
        from neochi import yomi_checked
        need(yomi_checked(d), "yomi_ok が今の台本の hash と同じ（全行の読み・アクセント・切れ目を見た）")
        # 2026/12/29 目で見落とした読みまちがい（〇〇ない封筒＝ブウトウ、通って＝カヨッテ など）は、yomi.md のカナでも機械で止める
        kana = re.sub(r"_", "", open(f"{d}/yomi.md").read()).replace("ツギハギ", "").replace("イマガワワ", "")   # 「つぎはぎ」「今川は」は正しい読み
        bad = [b for b in BAD_KANA if b in kana] if new else []
        need(not bad, f"yomi.md に、前に見つけた読みまちがいのカナがない {bad}")
    else:
        ng.append("yomi.md がまだない（読みの確認ができていない）")

    # --- 日付・時刻 ---
    pub = ep.get("publish")
    need(ep.get("publish_at", "").endswith("T20:00:00+09:00"), "本編は20:00公開")
    if new and pub:
        want = f"{dt.date.fromisoformat(pub) + dt.timedelta(days=3)} 20:00"
        need(ep.get("short_at") == want, f"ショートは本編の3日後の20:00（{want}）")
        need(int(ep.get("total_min", 0)) == 120, "total_min は120（2時間もの）")

    # --- サムネ ---
    need(bool(ep.get("series")), "シリーズ名がある（サムネの下の行）")
    need(ep.get("thumb_size") == 88, "サムネの文字の大きさは全部の回で88")
    need(bool(ep.get("thumb_catch")), "サムネのキャッチがある")
    need(bool(ep.get("thumb_avoid")), "サムネで顔の場所（thumb_avoid）を書いた")
    need(os.path.exists(f"{d}/thumb.jpg") or os.path.exists(f"{d}/thumb.png"), "サムネの絵がある")
    if new:
        arts = [f for f in os.listdir(d) if re.fullmatch(r"art\d+\.(jpg|png)", f)]
        need(len(arts) >= 18, f"場面の絵が18枚以上（今 {len(arts)}枚）")
        ch = ep.get("art_chapters")
        need(isinstance(ch, list) and len(ch) == len(arts), "art_chapters が絵の枚数と同じ数（絵を替える場所）")
        if isinstance(ch, list) and len(ch) == len(arts) and body:
            sys.path.insert(0, os.path.dirname(__file__))
            from neochi import art_marks
            try:   # 2026/12/29 見出しがない台本でも、絵が話の場面と合うように（等分にしない）
                need(all(isinstance(c, str) for c in ch), "art_chapters は台本の行の頭の言葉で書く（番号だと等分になる）")
                m = art_marks(ep, body) if all(isinstance(c, str) for c in ch) else [(1, 0)]
                need(m[0][1] == 0, "最初の絵は台本の1行目から")
            except SystemExit as e:
                ng.append(str(e))
    if ep.get("thumb_catch") and not ep.get("no_short"):
        # 2027/1/1 ボス: ショートに横長のサムネを付けると、ショート欄で上の文字が切れて人が右に寄る。
        # 必ず縦長（1080x1920）にして、ショート欄の切り方（上下150ずつ切れる）で文字も顔も入ることを、実際に作って確かめる
        try:
            import tempfile
            import neochi as N
            from PIL import Image
            N.check_short_thumb(ep)
            with tempfile.TemporaryDirectory() as t:
                N.short_thumb(N.owner_file(d, "thumb"), f"{t}/s.png", ep["thumb_catch"], ep.get("series") or f"「{ep.get('title', '')}」",
                              focus=N.short_focus(ep), light=ep.get("thumb_light", False), fixed=ep.get("thumb_size"))
                need(Image.open(f"{t}/s.png").size == (1080, 1920), "ショートのサムネは縦長1080x1920で、ショート欄でも文字と顔が切れない")
        except Exception as e:
            need(False, f"ショートのサムネがショート欄で切れる・作れない: {e}")
    need(os.path.exists(f"{d}/thumb_ok"), "サムネとショートのサムネをボスに見せてOKをもらった（thumb_ok）")

    if ep.get("publish", "") > SHORT_OK_FROM and not ep.get("no_short"):   # 本編のOK（thumb_ok）をショートのOKの代わりにしない
        so = f"{d}/short_ok"
        need(os.path.exists(so) and open(so).read().strip() == short_key(d),
             "ショートのサムネを、ショート欄の切り方の見本（short_sheet.py）でボスに見せてOKをもらった（short_ok）")

    # --- 説明・題 ---
    for k in ("title", "intro", "hook", "question", "ending_line", "yt_title", "short_title", "tags"):
        need(bool(ep.get(k)), f"episode.json に {k} がある")
    for k in ("intro", "hook", "question", "ending_line", "yt_title", "short_title"):
        v = ep.get(k) or ""
        need(not re.search(r"(と|とも)(言われ|いわれ|伝えられ)|諸説", v) or k == "intro", f"{k} に言いよどみの言葉がない")
    need(len(ep.get("yt_title", "")) <= 100 and len(ep.get("short_title", "")) <= 100, "YouTubeの題名は100字以内")
    return ng, ok


def main(d):
    ng, ok = check(d)
    for m in ok:
        print("OK ", m)
    for m in ng:
        print("NG ", m)
    print(f"\n{os.path.basename(d)}: OK {len(ok)} / NG {len(ng)}")
    return 1 if ng else 0


if __name__ == "__main__":
    sys.exit(max(main(a) for a in sys.argv[1:]))
