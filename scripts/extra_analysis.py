"""Extra quantitative analysis for Section IV of the report.

Reads results/workload/workload_runs.csv, results/srank/ranking_evaluation.csv and
results/benchmark_results.csv, and writes results/srank/extra_analysis.txt with:

  A. SRank vs WA-SRank per workload mix                      (Table X)
  B. Relative improvement and per-configuration spread
  C. Static-policy and random baselines                      (Table XI)
  D. Paired tests over the 18 configurations (Wilcoxon, bootstrap 95% CI)
  E. Ablation summary and change relative to full WA-SRank   (Table XII)
  F. Throughput and p95 mean/SD/CV at 50,000 orders, 4 clients (Table VII)
  G. Best-vs-runner-up throughput gap compared with the CV of the best schema
  H. Embedded vs referenced ratios and Welch t-tests         (Table V)

Ground truth is relative throughput (each schema's throughput divided by the mean of
the five schemas in the same repetition, averaged over repetitions).
Run from the repository root:  python scripts/extra_analysis.py
"""
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"
OUT = RES / "srank" / "extra_analysis.txt"
SEED = 0
N_BOOT = 10000

lines = []


def emit(*parts):
    text = " ".join(str(p) for p in parts)
    print(text)
    lines.append(text)


runs = pd.read_csv(RES / "workload" / "workload_runs.csv")
ev = pd.read_csv(RES / "srank" / "ranking_evaluation.csv")
ev = ev[ev.Ground_truth == "relative"]
prelim = pd.read_csv(RES / "benchmark_results.csv")

KEYS = ["Dataset_Orders", "Workload", "Clients"]
METRICS = ["Kendall_tau", "Spearman_rho", "Top1_hit", "Regret_pct"]
BASE, FULL = "SRank (baseline)", "WA-SRank (full)"

runs["rel"] = runs.Throughput_ops_s / runs.groupby(KEYS + ["Rep"]).Throughput_ops_s.transform("mean")
rel = runs.groupby(KEYS + ["Schema"]).rel.mean().unstack()
raw = runs.groupby(KEYS + ["Schema"]).Throughput_ops_s.mean().unstack()

# sanity check: our regret reproduces the stored one
chk = ev[ev.Method == BASE]
mine = [
    (rel.loc[(r.Dataset_Orders, r.Workload, r.Clients)].max()
     - rel.loc[(r.Dataset_Orders, r.Workload, r.Clients), r.Recommended])
    / rel.loc[(r.Dataset_Orders, r.Workload, r.Clients)].max() * 100
    for r in chk.itertuples()
]
emit("Check: max |regret recomputed - regret stored| =", round(float(np.max(np.abs(np.array(mine) - chk.Regret_pct.values))), 4))

# ---- A
emit("\n== A. SRank vs WA-SRank per workload mix (mean over 3 client counts)")
sub = ev[ev.Method.isin([BASE, FULL])]
emit(sub.groupby(["Dataset_Orders", "Workload", "Method"])[METRICS].mean().round(3).to_string())

# ---- B
emit("\n== B. Relative improvement and spread over configurations")
mean = ev.groupby(["Dataset_Orders", "Method"])[METRICS].mean()
for n in (10000, 50000):
    a, b = mean.loc[(n, BASE)], mean.loc[(n, FULL)]
    emit(n, "regret reduction %:", round((a.Regret_pct - b.Regret_pct) / a.Regret_pct * 100, 1),
         "| absolute (pp):", round(a.Regret_pct - b.Regret_pct, 2))
emit(sub.groupby(["Dataset_Orders", "Method"])[["Kendall_tau", "Regret_pct"]].agg(["mean", "std", "max"]).round(3).to_string())

# ---- C
emit("\n== C. Static-policy and random baselines (mean over 9 configurations per size)")
for n in (10000, 50000):
    r = rel.loc[n]
    best = r.max(axis=1)
    regret = {s: ((best - r[s]) / best * 100).mean() for s in r.columns}
    hit = {s: (r.idxmax(axis=1) == s).mean() for s in r.columns}
    emit(n, "regret % by always-recommending:", {s: round(float(v), 2) for s, v in regret.items()},
         "| random (expected):", round(float(np.mean(list(regret.values()))), 2))
    emit(n, "top-1 hit rate by always-recommending:", {s: round(float(v), 3) for s, v in hit.items()}, "| random: 0.2")
    emit(n, "WA-SRank (full) regret %:", round(mean.loc[(n, FULL)].Regret_pct, 2))

# ---- D
emit("\n== D. Paired tests, SRank vs WA-SRank (full), 18 configurations")
a = ev[ev.Method == BASE].sort_values(KEYS)
b = ev[ev.Method == FULL].sort_values(KEYS)
for m in ("Kendall_tau", "Spearman_rho", "Regret_pct", "Top1_hit"):
    d = b[m].values - a[m].values
    p = stats.wilcoxon(b[m].values, a[m].values).pvalue
    rng = np.random.default_rng(SEED)  # same seed for every metric
    boot = [rng.choice(d, len(d)).mean() for _ in range(N_BOOT)]
    lo, hi = np.percentile(boot, [2.5, 97.5])
    emit(m, "mean diff", round(d.mean(), 3), "| 95% bootstrap CI", (round(float(lo), 3), round(float(hi), 3)),
         "| Wilcoxon p", round(p, 4), "| WA higher/equal/lower:", int((d > 0).sum()), int((d == 0).sum()), int((d < 0).sum()))
for n in (10000, 50000):
    aa, bb = a[a.Dataset_Orders == n], b[b.Dataset_Orders == n]
    for m in ("Kendall_tau", "Regret_pct"):
        d = bb[m].values - aa[m].values
        emit(n, m, "mean diff", round(d.mean(), 3), "| higher/equal/lower:", int((d > 0).sum()), int((d == 0).sum()), int((d < 0).sum()))

# ---- E
emit("\n== E. Ablation summary (relative throughput)")
abl = ev[~ev.Method.str.contains("rho=")].groupby(["Dataset_Orders", "Method"])[METRICS].mean().round(4)
emit(abl.to_string())
emit("Change relative to full WA-SRank (delta tau-b, delta regret in pp):")
for n in (10000, 50000):
    f = abl.loc[(n, FULL)]
    for method in ("WA-SRank w/o F", "WA-SRank w/o A", "WA-SRank w/o R", BASE):
        r = abl.loc[(n, method)]
        emit(n, method, round(r.Kendall_tau - f.Kendall_tau, 4), round(r.Regret_pct - f.Regret_pct, 2))
emit("Recommended schema without each component:")
for method in ("WA-SRank w/o F", "WA-SRank w/o A", "WA-SRank w/o R"):
    rec = ev[ev.Method == method].groupby(["Dataset_Orders", "Workload"]).Recommended.agg(",".join)
    emit(method, rec.to_dict())

# ---- F
emit("\n== F. Throughput and p95 at 50,000 orders, 4 clients (mean, SD, CV%)")
t = runs[(runs.Dataset_Orders == 50000) & (runs.Clients == 4)]
g = t.groupby(["Workload", "Schema"]).agg(tp=("Throughput_ops_s", "mean"), sd=("Throughput_ops_s", "std"),
                                           p95=("P95_ms", "mean"), p95_sd=("P95_ms", "std"))
g["cv_pct"] = g.sd / g.tp * 100
emit(g.round(2).to_string())
cell = runs.groupby(KEYS + ["Schema"]).Throughput_ops_s.agg(["mean", "std"])
cell["cv"] = cell["std"] / cell["mean"] * 100
emit("CV% over all 90 schema-configuration cells:", cell.cv.describe().round(1).to_dict())
emit("CV% at 50,000 orders only:", cell.xs(50000, level=0).cv.describe().round(1).to_dict())

# ---- G
emit("\n== G. Lead of the best schema over the runner-up vs the best schema's CV (raw mean throughput)")
beyond = 0
for idx, row in raw.iterrows():
    s = row.sort_values(ascending=False)
    gap = (s.iloc[0] - s.iloc[1]) / s.iloc[0] * 100
    cv_best = cell.loc[idx + (s.index[0],), "cv"]
    beyond += gap > cv_best
    emit(idx, s.index[0], s.index[1], "gap %", round(gap, 1), "| CV of best %", round(cv_best, 1))
emit("Configurations where the gap exceeds the CV of the best schema:", int(beyond), "of", len(raw))

# ---- H
emit("\n== H. Embedded vs referenced (preliminary experiment, 30 measured runs per cell)")
for n, grp in prelim.groupby("Dataset_Orders"):
    for exp, h in grp.groupby("Experiment"):
        e = h[h.Model == "Embedded"].iloc[0]
        r = h[h.Model == "Referenced"].iloc[0]
        w = stats.ttest_ind_from_stats(e.avg_ms, e.std_dev_ms, 30, r.avg_ms, r.std_dev_ms, 30, equal_var=False)
        if e.avg_ms < r.avg_ms:
            ratio = "embedded %.2fx faster" % (r.avg_ms / e.avg_ms)
        else:
            ratio = "referenced %.1f%% lower" % ((e.avg_ms - r.avg_ms) / e.avg_ms * 100)
        emit(n, exp[:2], "emb %.4f (SD %.3f) ref %.4f (SD %.3f)" % (e.avg_ms, e.std_dev_ms, r.avg_ms, r.std_dev_ms),
             "|", ratio, "| Welch p = %.2g" % w.pvalue)

OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\nWritten", OUT)


