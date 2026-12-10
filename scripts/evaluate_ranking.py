"""Step 6: compare predicted schema rankings with measured performance, and plot results.

Run from the project root after srank_ecommerce.py and workload_benchmark.py:
  python scripts/evaluate_ranking.py

Ground truth per (dataset size, workload, client count), higher is better:
  relative (main) : each schema's throughput divided by the mean throughput of all five
                    schemas in the same repetition, then averaged over repetitions
  raw             : plain mean throughput of each schema over the repetitions
For each ranking method:
  Kendall tau-b, Spearman rho : rank agreement between predicted score and measured
                                throughput over the 5 schemas (n = 5, so these are
                                descriptive only; no significance is claimed)
  Top-1 hit                   : 1 if the recommended schema is the measured best; with
                                k tied recommendations it is 1/k if the best is among them
  Regret (%)                  : throughput lost by following the recommendation,
                                (best - recommended) / best * 100, averaged over ties

Output: results/srank/evaluation.md, results/srank/ranking_evaluation.csv,
        results/srank/ablation_summary.csv, results/workload/charts/*.png
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.stats import kendalltau, spearmanr  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SR_DIR = ROOT / "results" / "srank"
WL_DIR = ROOT / "results" / "workload"
CHARTS = WL_DIR / "charts"
SCHEMAS = ["S1", "S2", "S3", "S4", "S5"]
WORKLOAD_ORDER = ["read_heavy", "balanced", "write_heavy"]
COLORS = {"S1": "#d62728", "S2": "#1f77b4", "S3": "#2ca02c", "S4": "#ff7f0e", "S5": "#9467bd"}
MAIN_METHODS = ["SRank (baseline)", "WA-SRank (full)", "WA-SRank w/o F", "WA-SRank w/o A", "WA-SRank w/o R"]


def measured_summary(runs):
    runs = runs.copy()
    # Each repetition runs all five schemas back-to-back, so it is a block that shares the
    # machine's background load. Relative throughput = throughput / mean of its block.
    block = runs.groupby(["Dataset_Orders", "Workload", "Clients", "Rep"])["Throughput_ops_s"]
    runs["TP_rel"] = runs["Throughput_ops_s"] / block.transform("mean")
    g = runs.groupby(["Dataset_Orders", "Workload", "Clients", "Schema"])
    return g.agg(TP_mean=("Throughput_ops_s", "mean"), TP_std=("Throughput_ops_s", "std"),
                 TP_rel=("TP_rel", "mean"), TP_rel_std=("TP_rel", "std"),
                 P95_mean=("P95_ms", "mean"), P95_std=("P95_ms", "std"),
                 Mean_ms=("Mean_ms", "mean"), Reps=("Rep", "count"),
                 Errors=("Errors", "sum")).reset_index()


GROUND_TRUTHS = {"relative": "TP_rel", "raw": "TP_mean"}


def evaluate(pred, meas):
    rows = []
    for gt_name, gt_col in GROUND_TRUTHS.items():
        rows += evaluate_one(pred, meas, gt_name, gt_col)
    return pd.DataFrame(rows)


def evaluate_one(pred, meas, gt_name, gt_col):
    rows = []
    for (n, wl, c), m in meas.groupby(["Dataset_Orders", "Workload", "Clients"]):
        tp = m.set_index("Schema")[gt_col].reindex(SCHEMAS)
        best_tp = tp.max()
        best = tp.idxmax()
        for method, p in pred[(pred.Dataset_Orders == n) & (pred.Workload == wl)].groupby("Method"):
            sc = p.set_index("Schema")["Score"].reindex(SCHEMAS)
            top = list(p[p.Rank == 1].Schema)
            tau = kendalltau(sc, tp).statistic
            rho = spearmanr(sc, tp).statistic
            rows.append({"Ground_truth": gt_name, "Dataset_Orders": n, "Workload": wl, "Clients": c,
                         "Method": method,
                         "Recommended": "+".join(top), "Measured_best": best,
                         "Kendall_tau": round(tau, 4) if pd.notna(tau) else 0.0,
                         "Spearman_rho": round(rho, 4) if pd.notna(rho) else 0.0,
                         "Top1_hit": round((best in top) / len(top), 4),
                         "Regret_pct": round(sum((best_tp - tp[s]) / best_tp * 100 for s in top) / len(top), 3)})
    return rows


def grouped_bars(meas, n, clients, col, err, ylabel, title, fname):
    sub = meas[(meas.Dataset_Orders == n) & (meas.Clients == clients)]
    fig, ax = plt.subplots(figsize=(8, 4.2))
    width = 0.16
    for i, s in enumerate(SCHEMAS):
        vals = [sub[(sub.Workload == wl) & (sub.Schema == s)][col].mean() for wl in WORKLOAD_ORDER]
        errs = [sub[(sub.Workload == wl) & (sub.Schema == s)][err].mean() for wl in WORKLOAD_ORDER]
        xs = [k + (i - 2) * width for k in range(len(WORKLOAD_ORDER))]
        ax.bar(xs, vals, width, yerr=errs, capsize=3, label=s, color=COLORS[s])
    ax.set_xticks(range(len(WORKLOAD_ORDER)))
    ax.set_xticklabels([w.replace("_", "-") for w in WORKLOAD_ORDER])
    ax.set_ylabel(ylabel)
    ax.set_title(title)
    ax.legend(ncol=5, fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.1))
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(CHARTS / fname, dpi=300)
    plt.close(fig)


def client_scalability(meas, n, fname):
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.8), sharey=False)
    for ax, wl in zip(axes, WORKLOAD_ORDER):
        sub = meas[(meas.Dataset_Orders == n) & (meas.Workload == wl)]
        for s in SCHEMAS:
            d = sub[sub.Schema == s].sort_values("Clients")
            ax.errorbar(d.Clients, d.TP_mean, yerr=d.TP_std, marker="o", capsize=3, label=s, color=COLORS[s])
        ax.set_title(wl.replace("_", "-"))
        ax.set_xlabel("Concurrent clients")
        ax.set_xticks(sorted(sub.Clients.unique()))
        ax.grid(alpha=0.3)
    axes[0].set_ylabel("Throughput (ops/s)")
    axes[-1].legend(fontsize=8)
    fig.suptitle(f"Throughput vs concurrent clients ({n:,} orders, mean ± SD over repetitions)")
    fig.tight_layout()
    fig.savefig(CHARTS / fname, dpi=300)
    plt.close(fig)


def ranking_chart(summary, fname):
    sizes = sorted(summary.Dataset_Orders.unique())
    methods = [m for m in MAIN_METHODS if m in set(summary.Method)]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    width = 0.8 / len(sizes)
    for j, n in enumerate(sizes):
        d = summary[summary.Dataset_Orders == n].set_index("Method").reindex(methods)
        xs = [k + (j - (len(sizes) - 1) / 2) * width for k in range(len(methods))]
        axes[0].bar(xs, d.Kendall_tau_mean, width, label=f"{n:,} orders")
        axes[1].bar(xs, d.Regret_pct_mean, width, label=f"{n:,} orders")
    for ax, yl in zip(axes, ["Mean Kendall tau (higher is better)", "Mean regret % (lower is better)"]):
        ax.set_xticks(range(len(methods)))
        ax.set_xticklabels([m.replace("WA-SRank ", "WA ").replace(" (baseline)", "") for m in methods],
                           rotation=20, ha="right")
        ax.set_ylabel(yl)
        ax.grid(axis="y", alpha=0.3)
        ax.axhline(0, color="black", linewidth=0.8)
    axes[0].legend(fontsize=8)
    fig.suptitle("Ranking accuracy of SRank, WA-SRank and ablation variants")
    fig.tight_layout()
    fig.savefig(CHARTS / fname, dpi=300)
    plt.close(fig)


def storage_chart(storage, fname):
    piv = storage.pivot(index="Dataset_Orders", columns="Schema", values="Total_MB")[SCHEMAS]
    ax = piv.plot(kind="bar", figsize=(7, 4), color=[COLORS[s] for s in SCHEMAS], width=0.75)
    ax.set_ylabel("Storage (MB, data + indexes)")
    ax.set_xlabel("Dataset size (orders)")
    ax.set_title("Storage per schema")
    for cont in ax.containers:
        ax.bar_label(cont, fmt="%.1f", fontsize=7, padding=2)
    ax.margins(y=0.12)
    plt.xticks(rotation=0)
    plt.tight_layout()
    plt.savefig(CHARTS / fname, dpi=300)
    plt.close()


def md_table(df, cols, fmt=None):
    fmt = fmt or {}
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        out.append("| " + " | ".join(fmt[c](r[c]) if c in fmt else str(r[c]) for c in cols) + " |")
    return "\n".join(out)


def main():
    CHARTS.mkdir(parents=True, exist_ok=True)
    pred = pd.read_csv(SR_DIR / "predictions.csv")
    runs = pd.read_csv(WL_DIR / "workload_runs.csv")
    storage = pd.read_csv(WL_DIR / "storage.csv")
    meas = measured_summary(runs)
    ev = evaluate(pred, meas)
    ev.to_csv(SR_DIR / "ranking_evaluation.csv", index=False)

    summary = ev.groupby(["Ground_truth", "Dataset_Orders", "Method"]).agg(
        Kendall_tau_mean=("Kendall_tau", "mean"), Spearman_rho_mean=("Spearman_rho", "mean"),
        Top1_hit_rate=("Top1_hit", "mean"), Regret_pct_mean=("Regret_pct", "mean"),
        Regret_pct_max=("Regret_pct", "max"), Configs=("Kendall_tau", "count")).reset_index().round(4)
    summary.to_csv(SR_DIR / "ablation_summary.csv", index=False)

    sizes = sorted(meas.Dataset_Orders.unique())
    for n in sizes:
        c_mid = sorted(meas[meas.Dataset_Orders == n].Clients.unique())
        c_mid = c_mid[len(c_mid) // 2]
        grouped_bars(meas, n, c_mid, "TP_mean", "TP_std", "Throughput (ops/s)",
                     f"Throughput by schema and workload ({n:,} orders, {c_mid} clients)",
                     f"fig5_throughput_{n}.png")
        grouped_bars(meas, n, c_mid, "P95_mean", "P95_std", "p95 latency (ms)",
                     f"p95 latency by schema and workload ({n:,} orders, {c_mid} clients)",
                     f"fig6_p95_latency_{n}.png")
        client_scalability(meas, n, f"fig7_client_scalability_{n}.png")
    ranking_chart(summary[summary.Ground_truth == "relative"], "fig8_ranking_accuracy.png")
    storage_chart(storage, "fig9_storage_per_schema.png")

    # ---------------- markdown report
    f2 = lambda x: f"{x:.2f}"  # noqa: E731
    md = ["# Evaluation of predicted schema rankings against measured performance\n",
          "Generated by `scripts/evaluate_ranking.py` from `results/srank/predictions.csv` and "
          "`results/workload/workload_runs.csv`. Correlations use n = 5 schemas and are descriptive only.\n",
          "Ground truth `relative` (main): each repetition runs all five schemas back-to-back, so "
          "each schema's throughput is divided by the mean throughput of its repetition, then "
          "averaged over repetitions. This removes slowdowns that hit a whole repetition. "
          "Ground truth `raw`: plain mean throughput over repetitions.\n"]
    md.append("## Ablation summary (mean over all workload x client configurations)\n")
    md.append(md_table(summary, ["Ground_truth", "Dataset_Orders", "Method", "Kendall_tau_mean",
                                 "Spearman_rho_mean", "Top1_hit_rate", "Regret_pct_mean",
                                 "Regret_pct_max", "Configs"]))
    md.append("\n## Recommendation vs measured best, per configuration (relative ground truth)\n")
    main_ev = ev[(ev.Ground_truth == "relative")
                 & ev.Method.isin(["SRank (baseline)", "WA-SRank (full)"])].pivot_table(
        index=["Dataset_Orders", "Workload", "Clients", "Measured_best"], columns="Method",
        values=["Recommended", "Regret_pct", "Kendall_tau"], aggfunc="first").reset_index()
    main_ev.columns = [" ".join(c).strip() if isinstance(c, tuple) else c for c in main_ev.columns]
    md.append(md_table(main_ev, list(main_ev.columns)))
    md.append("\n## Measured throughput and p95 latency (mean ± SD over repetitions)\n")
    meas_tab = meas.copy()
    meas_tab["Throughput (ops/s)"] = meas_tab.apply(lambda r: f"{r.TP_mean:.1f} ± {r.TP_std:.1f}", axis=1)
    meas_tab["p95 (ms)"] = meas_tab.apply(lambda r: f"{r.P95_mean:.2f} ± {r.P95_std:.2f}", axis=1)
    meas_tab["Relative throughput"] = meas_tab.apply(lambda r: f"{r.TP_rel:.3f} ± {r.TP_rel_std:.3f}", axis=1)
    md.append(md_table(meas_tab, ["Dataset_Orders", "Workload", "Clients", "Schema", "Throughput (ops/s)",
                                  "Relative throughput", "p95 (ms)", "Reps", "Errors"]))
    md.append("\n## Storage\n")
    md.append(md_table(storage, ["Dataset_Orders", "Schema", "Data_MB", "Index_MB", "Total_MB"],
                       {"Data_MB": f2, "Index_MB": f2, "Total_MB": f2}))
    (SR_DIR / "evaluation.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    print(summary[summary.Method.isin(MAIN_METHODS)].to_string(index=False))
    if (meas.Errors > 0).any():
        print("WARNING: some runs reported errors; see the Errors column in evaluation.md")
    print(f"\nWritten {SR_DIR / 'evaluation.md'} and charts in {CHARTS}")


if __name__ == "__main__":
    main()
