"""Steps 2-4: apply SRank and WA-SRank to the e-commerce ERD and run the ablation study.

Run from the project root:  python scripts/srank_ecommerce.py
Output: results/srank/predictions.csv and results/srank/predictions.md

The same query, schema and workload definitions are used by load_schemas.py and
workload_benchmark.py, so the predicted and measured rankings refer to the same things.
"""
import csv
from pathlib import Path

from srank_model import Query, Schema, pair, pair_name, path_coverage, query_metrics, \
    srank, wa_srank, rank

OUT_DIR = Path(__file__).resolve().parent.parent / "results" / "srank"

# ---------------------------------------------------------------- ER model
CO = pair("Customer", "Orders")
OI = pair("Orders", "OrderItem")
IP = pair("OrderItem", "Product")
L = 3  # longest path: Customer - Orders - OrderItem - Product

N_PRODUCTS = 1_000          # fixed in generate_dataset.py
ITEMS_PER_ORDER = 4         # generate_dataset.py uses N_ITEMS = 4 x N_ORDERS

# ---------------------------------------------------------------- workload queries
QUERIES = [
    Query("Q1", "read", (OI,), "Orders", "Read one order with its items"),
    Query("Q2", "read", (CO, OI), "Customer", "Read a customer with all orders and items"),
    Query("Q3", "read", (OI, IP), "Orders", "Read one order with items and product details"),
    Query("Q4", "write", (OI,), "OrderItem", "Update the quantity and subtotal of one item"),
    Query("Q5", "write", (CO, OI), "Orders", "Insert a new order with 3 items for a customer"),
    Query("Q6", "write", (), "Product", "Rename a product (catalogue correction)"),
]

# Workload mixes: share of each query (percent).
WORKLOADS = {
    "read_heavy": {"Q1": 30, "Q2": 30, "Q3": 30, "Q4": 4, "Q5": 5, "Q6": 1},   # 90 % reads
    "balanced":   {"Q1": 17, "Q2": 17, "Q3": 16, "Q4": 25, "Q5": 20, "Q6": 5},  # 50 % reads
    "write_heavy": {"Q1": 4, "Q2": 3, "Q3": 3, "Q4": 45, "Q5": 35, "Q6": 10},   # 10 % reads
}

SCHEMA_LABELS = {
    "S1": "Full referencing (4 collections)",
    "S2": "Items embedded in orders",
    "S3": "Items + product snapshot embedded in orders",
    "S4": "Orders + items embedded in customers",
    "S5": "Orders + items + product snapshot embedded in customers",
}


def build_schemas(n_orders):
    """Schema graphs of S1-S5. Copies of Product depend on the data size."""
    n_items = ITEMS_PER_ORDER * n_orders
    product_copies = n_items / N_PRODUCTS  # each product appears in this many items on average
    return [
        Schema("S1", frozenset(), {}, {}, SCHEMA_LABELS["S1"]),
        Schema("S2", frozenset({OI}), {"OrderItem": 1}, {}, SCHEMA_LABELS["S2"]),
        # Product stays a top-level collection (catalogue); the snapshot is an extra copy
        Schema("S3", frozenset({OI, IP}), {"OrderItem": 1},
               {"Product": 1 + product_copies}, SCHEMA_LABELS["S3"]),
        Schema("S4", frozenset({CO, OI}), {"Orders": 1, "OrderItem": 2}, {}, SCHEMA_LABELS["S4"]),
        Schema("S5", frozenset({CO, OI, IP}), {"Orders": 1, "OrderItem": 2},
               {"Product": 1 + product_copies}, SCHEMA_LABELS["S5"]),
    ]


def n_max(n_orders):
    """Size of the largest entity set (order items), used to normalise the copy count."""
    return ITEMS_PER_ORDER * n_orders


# Ablation variants: (name, use_freq, use_access, use_redundancy)
VARIANTS = [
    ("WA-SRank (full)", True, True, True),
    ("WA-SRank w/o F", False, True, True),
    ("WA-SRank w/o A", True, False, True),
    ("WA-SRank w/o R", True, True, False),
]
RHO_SENSITIVITY = [0.5, 2.0]


def predictions(n_orders):
    """Rows: (Dataset_Orders, Workload, Method, Schema, Score, Rank)."""
    schemas = build_schemas(n_orders)
    rows = []
    base, _ = srank(schemas, QUERIES, L)
    base_rank = rank(base)
    for wl, mix in WORKLOADS.items():
        for s in schemas:  # SRank ignores the workload mix, so it is identical for every mix
            rows.append([n_orders, wl, "SRank (baseline)", s.sid, round(base[s.sid], 6) + 0.0, base_rank[s.sid]])
        for name, f, a, r in VARIANTS:
            sc = wa_srank(schemas, QUERIES, mix, L, n_max(n_orders), 1.0, f, a, r)
            rk = rank(sc)
            rows += [[n_orders, wl, name, s.sid, round(sc[s.sid], 6) + 0.0, rk[s.sid]] for s in schemas]
        for rho in RHO_SENSITIVITY:
            sc = wa_srank(schemas, QUERIES, mix, L, n_max(n_orders), rho)
            rk = rank(sc)
            rows += [[n_orders, wl, f"WA-SRank (rho={rho})", s.sid, round(sc[s.sid], 6) + 0.0, rk[s.sid]]
                     for s in schemas]
    return rows


def main(sizes=(10_000, 50_000)):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for n in sizes:
        rows += predictions(n)
    with open(OUT_DIR / "predictions.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Dataset_Orders", "Workload", "Method", "Schema", "Score", "Rank"])
        w.writerows(rows)

    # Human-readable summary
    schemas = build_schemas(sizes[-1])
    qm = query_metrics(QUERIES)
    md = ["# SRank and WA-SRank predictions for the e-commerce schemas\n",
          "Generated by `scripts/srank_ecommerce.py`. Rank 1 = recommended schema.\n",
          "## Schema alternatives\n", "| Schema | Description | Embedded pairs |", "|---|---|---|"]
    for s in schemas:
        md.append(f"| {s.sid} | {s.label} | {', '.join(pair_name(p) for p in sorted(s.embedded, key=pair_name)) or 'none'} |")
    md += ["\n## Path coverage PC(q, s) and QM(q)\n",
           "| Query | type | pairs | " + " | ".join(s.sid for s in schemas) + " | QM |",
           "|---|---|---|" + "---|" * len(schemas) + "---|"]
    for q in QUERIES:
        md.append(f"| {q.qid} | {q.kind} | {', '.join(pair_name(p) for p in q.pairs) or '-'} | "
                  + " | ".join(f"{path_coverage(q, s, L):.3f}" for s in schemas) + f" | {qm[q.qid][3]:.3f} |")
    for n in sizes:
        md.append(f"\n## Ranks at {n:,} orders\n")
        methods = list(dict.fromkeys(r[2] for r in rows))
        md.append("| Method | Workload | " + " | ".join(s.sid for s in schemas) + " | recommended |")
        md.append("|---|---|" + "---|" * len(schemas) + "---|")
        for m in methods:
            for wl in WORKLOADS:
                sub = {r[3]: r for r in rows if r[0] == n and r[1] == wl and r[2] == m}
                best = ", ".join(sid for sid, r in sub.items() if r[5] == 1)
                md.append(f"| {m} | {wl} | " + " | ".join(f"{sub[s.sid][5]} ({sub[s.sid][4]:.3f})" for s in schemas)
                          + f" | {best} |")
    (OUT_DIR / "predictions.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    for n in sizes:
        for wl in WORKLOADS:
            pick = {m: [r[3] for r in rows if r[0] == n and r[1] == wl and r[2] == m and r[5] == 1]
                    for m in ("SRank (baseline)", "WA-SRank (full)")}
            print(f"[{n:,}] {wl:11s} SRank -> {pick['SRank (baseline)']}  WA-SRank -> {pick['WA-SRank (full)']}")
    print(f"Written {OUT_DIR / 'predictions.csv'}")


if __name__ == "__main__":
    main()
