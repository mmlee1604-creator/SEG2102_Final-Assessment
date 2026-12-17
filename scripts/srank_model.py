"""SRank and the workload-aware extension WA-SRank.

SRank is re-implemented from the description in:
  S. Sachdeva, N. Bansal, H. Bansal, "SRank: Guiding schema selection in NoSQL
  document stores," Data & Knowledge Engineering, vol. 154, 102360, 2024,
  doi:10.1016/j.datak.2024.102360 (Section 3). The authors did not release code.

SRank (baseline, Section 3.3 of the paper)
  PC(q, s)  = (number of entity pairs of q that schema s embeds) / L
  FL_i, FR_i, FW_i = number of all / read / write queries whose query graph contains pair i
  QM(q)     = ( sum FL / n_all  +  sum FR / n_read  +  sum FW / n_write ) / 3
              where the FR term is used only for read queries and the FW term only
              for write queries (this is what Table 5 of the paper computes)
  SRank(s)  = mean over queries of ( PC(q, s) + QM(q) )

WA-SRank (proposed). Three components can be switched off for the ablation study:
  F  frequency weighting  : weight each query by its share of the workload mix
                            instead of the unweighted mean.
  A  access-root awareness: a read pays depth(root)/L when the entity it starts from
                            is nested inside another document; a write keeps the
                            PC benefit only when its target entity is a top-level
                            document, otherwise it pays depth(target)/L.
  R  redundancy penalty   : a write whose target entity is stored as several copies
                            pays rho * log10(copies) / log10(n_max).
                            (The paper calls this weight lambda, to avoid a clash
                            with Spearman's rho.)
  WA-SRank(s) = sum_q w_q * U(q, s).  QM is dropped because it does not depend on s.
  With F, A and R all switched off, WA-SRank ranks schemas exactly like SRank.
"""
from dataclasses import dataclass, field
import math


def pair(a, b):
    """Unordered entity pair (an edge of the ER model)."""
    return frozenset((a, b))


def pair_name(p):
    return "-".join(sorted(p))


@dataclass(frozen=True)
class Query:
    qid: str
    kind: str        # "read" or "write"
    pairs: tuple     # entity pairs in the query graph (Definition 3/4 of the paper)
    root: str        # read: entity the query starts from; write: entity created or modified
    description: str = ""


@dataclass
class Schema:
    sid: str
    embedded: frozenset                          # pairs stored by embedding (SG edge weight 1)
    depth: dict = field(default_factory=dict)    # entity -> nesting depth, 0 = top-level document
    copies: dict = field(default_factory=dict)   # entity -> stored copies per instance (1 = no duplication)
    label: str = ""


# ---------------------------------------------------------------- SRank (baseline)
def path_coverage(q, s, L):
    return sum(1 for p in q.pairs if p in s.embedded) / L


def pair_frequencies(queries):
    """Table 4 of the paper: FL, FR, FW per entity pair."""
    pairs = sorted({p for q in queries for p in q.pairs}, key=pair_name)
    freq = {}
    for p in pairs:
        fl = sum(1 for q in queries if p in q.pairs)
        fr = sum(1 for q in queries if q.kind == "read" and p in q.pairs)
        fw = sum(1 for q in queries if q.kind == "write" and p in q.pairs)
        freq[p] = (fl, fr, fw)
    return freq


def query_metrics(queries):
    """Table 5 of the paper: QM per query. Returns {qid: (a, b, c, QM)}."""
    freq = pair_frequencies(queries)
    n_all = len(queries)
    n_read = sum(1 for q in queries if q.kind == "read")
    n_write = n_all - n_read
    out = {}
    for q in queries:
        a = sum(freq[p][0] for p in q.pairs) / n_all
        b = sum(freq[p][1] for p in q.pairs) / n_read if q.kind == "read" and n_read else 0.0
        c = sum(freq[p][2] for p in q.pairs) / n_write if q.kind == "write" and n_write else 0.0
        out[q.qid] = (a, b, c, (a + b + c) / 3)
    return out


def srank(schemas, queries, L):
    """Returns ({sid: SRank}, {(sid, qid): PC + QM}) as in Table 6 of the paper."""
    qm = query_metrics(queries)
    per_query, total = {}, {}
    for s in schemas:
        vals = []
        for q in queries:
            v = path_coverage(q, s, L) + qm[q.qid][3]
            per_query[(s.sid, q.qid)] = v
            vals.append(v)
        total[s.sid] = sum(vals) / len(vals)
    return total, per_query


# ---------------------------------------------------------------- WA-SRank (proposed)
def wa_utility(q, s, L, n_max, rho=1.0, use_access=True, use_redundancy=True):
    pc = path_coverage(q, s, L)
    if use_access:
        d = s.depth.get(q.root, 0)
        if q.kind == "read":
            u = pc - d / L
        else:
            u = pc if d == 0 else -d / L
    else:
        u = pc
    if use_redundancy and q.kind == "write":
        c = s.copies.get(q.root, 1)
        if c > 1:
            u -= rho * math.log10(c) / math.log10(n_max)
    return u


def wa_srank(schemas, queries, weights, L, n_max, rho=1.0,
             use_freq=True, use_access=True, use_redundancy=True):
    """weights: {qid: share of the workload}; shares are normalised to sum to 1."""
    if use_freq:
        tot = sum(weights[q.qid] for q in queries)
        w = {q.qid: weights[q.qid] / tot for q in queries}
    else:
        w = {q.qid: 1 / len(queries) for q in queries}
    return {s.sid: sum(w[q.qid] * wa_utility(q, s, L, n_max, rho, use_access, use_redundancy)
                       for q in queries)
            for s in schemas}


def rank(scores, higher_is_better=True, ndigits=9):
    """Competition ranking (1 = best); equal scores (after rounding) share a rank."""
    keyed = {k: round(v, ndigits) for k, v in scores.items()}
    ordered = sorted(set(keyed.values()), reverse=higher_is_better)
    out, pos = {}, 1
    for val in ordered:
        group = [k for k in keyed if keyed[k] == val]
        for k in group:
            out[k] = pos
        pos += len(group)
    return out
