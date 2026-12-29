"""できあがった動画が、今の読み（台本＋辞書）で作られているかを見る。ちがう回は、変わった語を見て、必要なら done.json を消して作り直す。"""
import glob, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import neochi as n
for f in sorted(glob.glob(f"{n.ROOT}/*/done.json")):
    d = os.path.dirname(f)
    y = json.load(open(f)).get("yomi")
    if y and os.path.exists(f"{d}/script.txt"):
        print("OK" if y == n.script_hash(d) else "NG（作ったあとに読みが変わった）", os.path.basename(d))
