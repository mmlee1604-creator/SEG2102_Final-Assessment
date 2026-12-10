"""Step 1: reproduce the SRank computation on the paper's Hotel Reservation System (HRS) case.

Run from the project root:  python scripts/srank_reproduce_hrs.py
Output: results/srank/hrs_reproduction.md and results/srank/hrs_reproduction.csv

Inputs taken from the paper (Sachdeva et al., DKE 2024):
  * entity pairs and query graphs: reconstructed from Table 4 and Table 5 (the access
    counts in Table 5 identify which pairs each query uses; see QUERIES below);
  * schema alternatives S1-S7: Fig. 3/4 are images, so the embedded pairs of each
    schema are inferred as the subset of pairs that best reproduces Table 3;
  * published Tables 3, 5, 6 and 15, used only for comparison.
Published values are labelled "paper"; values computed by this script are labelled "ours".
"""
import csv
import itertools
from pathlib import Path

from scipy.stats import spearmanr, kendalltau

from srank_model import Query, Schema, pair, pair_name, path_coverage, pair_frequencies, \
    query_metrics, srank, rank

OUT_DIR = Path(__file__).resolve().parent.parent / "results" / "srank"

GR = pair("Guest", "Reservation")
RR = pair("Reservation", "Room")
RA = pair("Room", "RoomToAmenity")
AA = pair("RoomToAmenity", "Amenity")
RH = pair("Room", "Hotel")
PAIRS = [GR, RR, RA, AA, RH]
L = 5  # longest path in the HRS ER model (Section 3.3.1)

# Query graphs. Table 5 lists, per query, the Frequent Lookup values of its pairs
# (Q1: 4+4+3+3, Q2: 4+4, ...) and Table 4 gives FL/FR/FW per pair; the only
# assignment consistent with both tables is the one below.
QUERIES = [
    Query("Q1", "read", (GR, RR, RA, AA), "Guest", "Room amenities for a guest's reservation"),
    Query("Q2", "read", (RR, RH), "Hotel", "ReservationID of a hotel where a room is available"),
    Query("Q3", "read", (GR, RR, RH), "Guest", "HotelID for which a guest made a reservation"),
    Query("Q4", "read", (RH, RA, AA), "Hotel", "Room rate based on hotel and room amenity"),
    Query("Q5", "write", (GR, RR, RH), "Guest", "Update GuestID of a checked-out guest"),
    Query("Q6", "write", (GR,), "Guest", "Insert a new guest for a reservation"),
    Query("Q7", "write", (RA, AA), "Room", "Update room amenities by RoomID"),
]

# ---- published values (paper) ----
PAPER_T3 = {  # Table 3: numerator of path coverage (denominator is 5)
    "S1": [0, 0, 0, 0, 0, 0, 0],
    "S2": [4, 2, 3, 3, 3, 1, 2],
    "S3": [3, 2, 2, 2, 2, 1, 1],
    "S4": [4, 1, 2, 2, 2, 1, 2],
    "S5": [3, 1, 2, 3, 2, 1, 2],
    "S6": [2, 1, 2, 2, 2, 1, 1],
    "S7": [2, 1, 1, 3, 1, 0, 2],
}
PAPER_T4 = {GR: (4, 2, 2), RR: (4, 3, 1), RA: (3, 2, 1), AA: (3, 2, 1), RH: (4, 3, 1)}
PAPER_T5_QM = {"Q1": 1.4, "Q2": 0.9, "Q3": 1.2, "Q4": 1.1, "Q5": 1.0, "Q6": 0.4, "Q7": 0.5}
PAPER_T6 = {  # Table 6: per-query PC + QM, then SRank
    "S1": ([1.4, 0.9, 1.2, 1.1, 1.0, 0.4, 0.5], 0.9),
    "S2": ([2.2, 1.3, 1.8, 1.7, 1.6, 0.6, 0.9], 1.4),
    "S3": ([2.0, 1.3, 1.6, 1.5, 1.4, 0.6, 0.7], 1.3),
    "S4": ([2.2, 1.1, 1.6, 1.5, 1.4, 0.6, 0.9], 1.3),
    "S5": ([2.0, 1.1, 1.6, 1.7, 1.4, 0.6, 0.9], 1.3),
    "S6": ([1.8, 1.1, 1.6, 1.5, 1.4, 0.6, 0.7], 1.2),
    "S7": ([1.8, 1.1, 1.4, 1.7, 1.2, 0.4, 0.9], 1.2),
}
PAPER_T15 = {  # Table 15: AQRT ms, TSS MB, AS ms, ATP ops/min, AL
    "AQRT": [3181.8, 2041.4, 2467.8, 2635.0, 2504.4, 2701.9, 2949.0],
    "TSS": [2647.8, 2895.0, 2746.0, 2729.0, 2757.0, 2733.0, 3088.0],
    "AS": [2499.5, 1779.1, 2064.1, 2095.4, 2109.9, 2250.7, 2391.4],
    "ATP": [798.5, 742.0, 756.5, 764.5, 764.5, 781.0, 785.8],
    "AL": [19.1, 16.5, 17.3, 17.1, 17.2, 18.1, 18.5],
}
METRIC_DIRECTION = {"AQRT": "lower is better", "TSS": "lower is better", "AS": "lower is better",
                    "ATP": "higher is better", "AL": "lower is better"}


def infer_schemas():
    """For each schema, pick the embedded-pair subset that best reproduces Table 3.

    Primary criterion: fewest Table 3 cells that differ. Tie-break: the row total closest
    to the published row total (this keeps the schema's SRank closest to Table 6), then
    the order of PAIRS, so the choice is deterministic.
    """
    schemas, notes = [], {}
    for sid, target in PAPER_T3.items():
        candidates = []
        for bits in itertools.product([1, 0], repeat=len(PAIRS)):
            emb = frozenset(p for p, b in zip(PAIRS, bits) if b)
            got = [sum(1 for p in q.pairs if p in emb) for q in QUERIES]
            err = sum(1 for g, t in zip(got, target) if g != t)
            candidates.append((err, abs(sum(got) - sum(target)), emb))
        best_err = min(c[0] for c in candidates)
        ties = [c for c in candidates if c[0] == best_err]
        best = min(ties, key=lambda c: c[1])  # min() keeps the first of equal keys
        schemas.append(Schema(sid, best[2]))
        notes[sid] = (best_err, len(ties))
    return schemas, notes


def r1(x):
    return round(x + 1e-9, 1)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    schemas, notes = infer_schemas()
    freq = pair_frequencies(QUERIES)
    qm = query_metrics(QUERIES)
    total, per_query = srank(schemas, QUERIES, L)
    rows, md = [], []

    md.append("# SRank reproduction on the HRS case (Sachdeva et al., DKE 2024)\n")
    md.append("Generated by `scripts/srank_reproduce_hrs.py`. \"paper\" = published value, "
              "\"ours\" = value computed by the re-implementation.\n")

    # Table 4
    md.append("## Table 4: pair frequencies (FL, FR, FW)\n")
    md.append("| Entity pair | paper | ours | match |\n|---|---|---|---|")
    t4_ok = 0
    for p in PAIRS:
        ok = freq[p] == PAPER_T4[p]
        t4_ok += ok
        md.append(f"| {pair_name(p)} | {PAPER_T4[p]} | {freq[p]} | {'yes' if ok else 'NO'} |")
        rows.append(["T4", pair_name(p), "", str(PAPER_T4[p]), str(freq[p]), ok])
    md.append(f"\n{t4_ok}/{len(PAIRS)} rows match.\n")

    # Table 5
    md.append("## Table 5: query metric QM\n")
    md.append("| Query | a (FL) | b (FR) | c (FW) | QM ours | QM ours (1 dp) | QM paper | match |")
    md.append("|---|---|---|---|---|---|---|---|")
    t5_ok = 0
    for q in QUERIES:
        a, b, c, v = qm[q.qid]
        ok = r1(v) == PAPER_T5_QM[q.qid]
        t5_ok += ok
        md.append(f"| {q.qid} | {a:.3f} | {b:.3f} | {c:.3f} | {v:.3f} | {r1(v)} | "
                  f"{PAPER_T5_QM[q.qid]} | {'yes' if ok else 'NO'} |")
        rows.append(["T5", q.qid, "", PAPER_T5_QM[q.qid], round(v, 4), ok])
    md.append(f"\n{t5_ok}/{len(QUERIES)} values match after rounding to one decimal place.\n")

    # Table 3
    md.append("## Table 3: path coverage (numerator out of L = 5)\n")
    md.append("Embedded pairs are inferred per schema as the subset that best reproduces Table 3.\n")
    md.append("| Schema | inferred embedded pairs | Q1..Q7 paper | Q1..Q7 ours | cells that differ |")
    md.append("|---|---|---|---|---|")
    t3_diff = 0
    for s in schemas:
        got = [sum(1 for p in q.pairs if p in s.embedded) for q in QUERIES]
        diff = [f"{q.qid} (paper {t}, ours {g})" for q, g, t in zip(QUERIES, got, PAPER_T3[s.sid]) if g != t]
        t3_diff += len(diff)
        emb = ", ".join(pair_name(p) for p in sorted(s.embedded, key=pair_name)) or "none"
        amb = f" ({notes[s.sid][1]} equally good subsets)" if notes[s.sid][1] > 1 else ""
        md.append(f"| {s.sid} | {emb}{amb} | {PAPER_T3[s.sid]} | {got} | {'; '.join(diff) or 'none'} |")
        for q, g, t in zip(QUERIES, got, PAPER_T3[s.sid]):
            rows.append(["T3", s.sid, q.qid, t, g, g == t])
    md.append(f"\n{49 - t3_diff}/49 cells match. A differing cell means no single choice of "
              "embedded/referenced pairs reproduces that row of Table 3, i.e. the published row "
              "is internally inconsistent with the query graphs of Table 5.\n")

    # Table 6
    md.append("## Table 6: SRank\n")
    md.append("| Schema | SRank ours | SRank ours (1 dp) | SRank paper | rank ours | rank paper | per-query cells that differ |")
    md.append("|---|---|---|---|---|---|---|")
    ours_rank = rank(total)  # exact values; the paper only publishes values rounded to 1 dp
    paper_rank = rank({k: v[1] for k, v in PAPER_T6.items()})
    t6_cells_ok = 0
    for s in schemas:
        diffs = []
        for i, q in enumerate(QUERIES):
            ours = r1(per_query[(s.sid, q.qid)])
            ok = abs(ours - PAPER_T6[s.sid][0][i]) < 1e-9
            t6_cells_ok += ok
            if not ok:
                diffs.append(f"{q.qid} (paper {PAPER_T6[s.sid][0][i]}, ours {ours})")
            rows.append(["T6", s.sid, q.qid, PAPER_T6[s.sid][0][i], round(per_query[(s.sid, q.qid)], 4), ok])
        rows.append(["T6", s.sid, "SRank", PAPER_T6[s.sid][1], round(total[s.sid], 4),
                     r1(total[s.sid]) == PAPER_T6[s.sid][1]])
        md.append(f"| {s.sid} | {total[s.sid]:.3f} | {r1(total[s.sid])} | {PAPER_T6[s.sid][1]} | "
                  f"{ours_rank[s.sid]} | {paper_rank[s.sid]} | {'; '.join(diffs) or 'none'} |")
    md.append(f"\n{t6_cells_ok}/49 per-query cells match after rounding. Both rankings recommend "
              f"{', '.join(k for k, v in ours_rank.items() if v == 1)} (ours) and "
              f"{', '.join(k for k, v in paper_rank.items() if v == 1)} (paper).\n")

    # QM does not depend on the schema
    md.append("## Observation: QM does not change the ranking\n")
    pc_only = {s.sid: sum(path_coverage(q, s, L) for q in QUERIES) / len(QUERIES) for s in schemas}
    mean_qm = sum(v[3] for v in qm.values()) / len(qm)
    same = all(abs(total[k] - pc_only[k] - mean_qm) < 1e-12 for k in total)
    md.append(f"SRank(s) - mean PC(s) = {mean_qm:.4f} for every schema: {same}. QM depends only on the "
              "query, so it adds the same constant to every schema and the ranking is decided by "
              "path coverage alone, which rewards embedding for read and write queries alike.\n")

    # Paper's own validation, re-checked with rank correlation
    md.append("## Re-checking the paper's validation (published Table 6 vs published Table 15)\n")
    md.append("Rank correlation between the published SRank and each published performance metric. "
              "A good ranking needs a negative correlation for 'lower is better' metrics and a "
              "positive one for 'higher is better' metrics. n = 7 schemas.\n")
    md.append("| Metric | direction | Spearman rho | Kendall tau | agrees with SRank? |")
    md.append("|---|---|---|---|---|")
    sr = [PAPER_T6[f"S{i}"][1] for i in range(1, 8)]
    for m, vals in PAPER_T15.items():
        rho = spearmanr(sr, vals).statistic
        tau = kendalltau(sr, vals).statistic
        good = (rho < 0) if METRIC_DIRECTION[m] == "lower is better" else (rho > 0)
        md.append(f"| {m} | {METRIC_DIRECTION[m]} | {rho:.3f} | {tau:.3f} | {'yes' if good else 'no'} |")
        rows.append(["T15_corr", m, METRIC_DIRECTION[m], "", round(rho, 4), good])
    md.append("\nAQRT = average query response time, TSS = total storage, AS = average response time "
              "after scaling, ATP = average throughput, AL = average latency (all from Table 15).\n")

    (OUT_DIR / "hrs_reproduction.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    with open(OUT_DIR / "hrs_reproduction.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Table", "Item", "Sub", "Paper", "Ours", "Match"])
        w.writerows(rows)

    print(f"Table 4: {t4_ok}/5 match | Table 5: {t5_ok}/7 match | "
          f"Table 3: {49 - t3_diff}/49 cells match | Table 6: {t6_cells_ok}/49 cells match")
    print("SRank ours :", {k: round(v, 3) for k, v in total.items()})
    print("SRank paper:", {k: v[1] for k, v in PAPER_T6.items()})
    print(f"Written {OUT_DIR / 'hrs_reproduction.md'}")


if __name__ == "__main__":
    main()
