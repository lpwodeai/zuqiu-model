# -*- coding: utf-8 -*-
"""大样本分歧度复测（选项 C）：MD 解析 346 份 + as-of Elo 替换 + join 赛果
输出：三维度分档命中率梯度 → 定扣分档位。全程只读。"""
import os, sys, math, json, sqlite3
from collections import Counter, defaultdict

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from analyze_submodel_wdl_asof_replay import collect_samples, elo_wdl_from_asof
from analyze_elo_leak_audit import replay_elo, asof_lookup
from team_names import normalize_team_name as norm

DB = os.path.join(BASE, "data", "odds.db")
OUT_JSON = os.path.join(BASE, "reports", "divergence_replay_md346.json")

MODELS = ["Dixon-Coles", "XGBoost", "LightGBM", "Elo", "贝叶斯"]

def main():
    samples, n_recs = collect_samples()
    print(f"[样本] 报告 {n_recs} 份去重 → join 赛果 {len(samples)} 场")

    hist, _ = replay_elo()
    print(f"[Elo] replay_elo 完成: {len(hist)} 队")

    # 主预测命中：join post_match_review（生产 Stacking 命中）
    conn = sqlite3.connect(DB)
    pmr = {}
    for d, h, a, wc in conn.execute(
            "SELECT match_date, home_team, away_team, wdl_correct FROM post_match_review "
            "WHERE wdl_correct IS NOT NULL"):
        pmr.setdefault((d, norm(h), norm(a)), wc)
    conn.close()

    data = []
    n_elo_asof, n_pmr = 0, 0
    for s in samples:
        sub = dict(s["sub"])
        if len(sub) < 5:
            continue
        # Elo as-of 替换
        eh, mh = asof_lookup(hist, norm(s["h"]), s["dt"])
        ea, ma = asof_lookup(hist, norm(s["a"]), s["dt"])
        sub["Elo"] = elo_wdl_from_asof(eh, mh, ea, ma)
        n_elo_asof += 1

        # 三维度
        stds = []
        for k in range(3):
            vals = [sub[m][k] for m in MODELS]
            mu = sum(vals) / len(vals)
            stds.append(math.sqrt(sum((v - mu) ** 2 for v in vals) / len(vals)))
        std_mean = sum(stds) / 3
        votes = [max(range(3), key=lambda i: sub[m][i]) for m in MODELS]
        cnt = Counter(votes)
        consensus = max(cnt.values()) / 5.0
        morph = ":".join(str(cnt[k]) for k in sorted(cnt, key=lambda x: -cnt[x]))
        ent = -sum((v / 5.0) * math.log(v / 5.0) for v in cnt.values())

        # 命中：优先 post_match_review 生产命中，否则简单平均 argmax
        key = (s["dt"], norm(s["h"]), norm(s["a"]))
        if key in pmr:
            hit = int(pmr[key]); src = "pmr"; n_pmr += 1
        else:
            avg = [sum(sub[m][i] for m in MODELS) / 5 for i in range(3)]
            hit = int(max(range(3), key=lambda i: avg[i]) == s["actual"]); src = "avg"
        data.append({"dt": s["dt"], "lg": s["lg"], "h": s["h"], "a": s["a"],
                     "actual": s["actual"], "hit": hit, "src": src,
                     "std": round(std_mean, 4), "consensus": consensus,
                     "entropy": round(ent, 4), "morph": morph})

    print(f"[处理] 有效样本 {len(data)}（Elo as-of 替换 {n_elo_asof}，pmr 命中源 {n_pmr}）")

    def pb(xs, ys):
        n = len(xs); mx = sum(xs)/n; my = sum(ys)/n
        cov = sum((x-mx)*(y-my) for x, y in zip(xs, ys))
        sx = math.sqrt(sum((x-mx)**2 for x in xs)); sy = math.sqrt(sum((y-my)**2 for y in ys))
        return cov/(sx*sy) if sx*sy > 0 else 0.0

    hits = [d["hit"] for d in data]
    base = sum(hits)/len(hits)
    print(f"\n基准命中率: {base:.3f} ({sum(hits)}/{len(hits)})")
    for m in ["std", "consensus", "entropy"]:
        print(f"  r({m}, hit) = {pb([d[m] for d in data], hits):+.3f}")

    def band(key, bands):
        print(f"\n=== {key} 分档 ===")
        for lo, hi, label in bands:
            sub = [d for d in data if lo <= d[key] < hi]
            if sub:
                hr = sum(d["hit"] for d in sub)/len(sub)
                print(f"  {label}: n={len(sub)} 命中率={hr:.3f} (Δ={hr-base:+.3f})")

    band("std", [(0,0.05,"std<0.05"),(0.05,0.08,"0.05-0.08"),(0.08,0.10,"0.08-0.10"),(0.10,0.13,"0.10-0.13"),(0.13,1.0,">=0.13")])
    band("consensus", [(0.99,1.01,"5:0"),(0.79,0.99,"4:1"),(0.59,0.79,"3:2"),(0.0,0.59,"<=2")])
    band("entropy", [(0,0.3,"熵<0.3"),(0.3,0.6,"0.3-0.6"),(0.6,0.9,"0.6-0.9"),(0.9,1.2,"0.9-1.2"),(1.2,2.0,">=1.2")])

    print("\n=== 形态 ===")
    for m, n in Counter(d["morph"] for d in data).most_common():
        sub = [d for d in data if d["morph"]==m]
        print(f"  {m}: n={n} 命中率={sum(d['hit'] for d in sub)/len(sub):.3f}")

    # 交叉：std × consensus（定扣分档位的核心矩阵）
    print("\n=== std × consensus 交叉（n / 命中率）===")
    cells = defaultdict(list)
    for d in data:
        sb = "低" if d["std"]<0.05 else ("中" if d["std"]<0.10 else "高")
        cb = {1.0:"5:0",0.8:"4:1",0.6:"3:2"}.get(d["consensus"],"其他")
        cells[(sb,cb)].append(d["hit"])
    for (sb,cb),hs in sorted(cells.items()):
        print(f"  std={sb} × {cb}: n={len(hs)} 命中率={sum(hs)/len(hs):.3f}")

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    print(f"\n明细已存 {OUT_JSON}")

if __name__ == "__main__":
    main()
