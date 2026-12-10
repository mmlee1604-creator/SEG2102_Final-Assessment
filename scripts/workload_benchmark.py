"""Step 6 measurements: run mixed workloads Q1-Q6 against the schema databases S1-S5.

Run from the project root, after load_schemas.py has loaded the same size:
  python scripts/workload_benchmark.py --verify-only        # correctness/integrity checks only
  python scripts/workload_benchmark.py                      # checks, then the full benchmark

For every (workload mix, client count, repetition, schema) the script runs a closed-loop
benchmark: each client thread repeatedly picks a query at random according to the mix
(seeded), executes it and records its latency. A warm-up period is run first and not
recorded. Schemas are visited in a rotated order in each repetition. After each run the
inserted test orders are removed and every updated item and product is restored, so all
runs start from the loaded state.

Output (rows for other dataset sizes are kept, rows for this size are replaced):
  results/workload/workload_runs.csv     one row per run: throughput, mean/p50/p95/p99 latency
  results/workload/workload_queries.csv  one row per run and query: count, mean, p95
  results/workload/storage.csv           data + index size per schema
  results/workload/verification_<N>.txt  result of the correctness/integrity checks
"""
import argparse
import csv
import itertools
import random
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from pymongo import MongoClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from load_schemas import DB_NAMES, build_data  # noqa: E402
from srank_ecommerce import WORKLOADS  # noqa: E402

MONGO_URI = "mongodb://localhost:27017/"
OUT_DIR = Path(__file__).resolve().parent.parent / "results" / "workload"
QIDS = ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"]
SEED = 2102
SETTLE_SECONDS = 2.0


class Catalog:
    """In-memory copy of the loaded data, used to pick valid targets and restore state."""

    def __init__(self, n_orders):
        customers, products, orders, items = build_data(n_orders)
        self.n_orders = n_orders
        self.customer_ids = [c["CustomerID"] for c in customers]
        self.order_ids = [o["OrderID"] for o in orders]
        self.products = {p["ProductID"]: p for p in products}
        self.product_ids = list(self.products)
        self.items_by_order = {}
        self.item = {}
        for it in items:
            self.items_by_order.setdefault(it["OrderID"], []).append(it["OrderItemID"])
            self.item[(it["OrderID"], it["OrderItemID"])] = it


class SchemaOps:
    """Q1-Q6 for one schema. Each method performs exactly one logical operation."""

    def __init__(self, sid, db, cat):
        self.sid, self.db, self.cat = sid, db, cat
        self.lock = threading.Lock()
        self.new_ids = itertools.count(1)
        self.touched_items, self.touched_products = set(), set()

    # ---- reads
    def q1(self, oid):
        s, db = self.sid, self.db
        if s == "S1":
            return list(db.orders.aggregate([
                {"$match": {"OrderID": oid}},
                {"$lookup": {"from": "orderItems", "localField": "OrderID",
                             "foreignField": "OrderID", "as": "Items"}}]))
        if s in ("S2", "S3"):
            return db.orders.find_one({"OrderID": oid})
        return db.customers.find_one({"Orders.OrderID": oid}, {"CustomerID": 1, "Orders.$": 1})

    def q2(self, cid):
        s, db = self.sid, self.db
        if s == "S1":
            return list(db.customers.aggregate([
                {"$match": {"CustomerID": cid}},
                {"$lookup": {"from": "orders", "localField": "CustomerID",
                             "foreignField": "CustomerID", "as": "Orders",
                             "pipeline": [{"$lookup": {"from": "orderItems", "localField": "OrderID",
                                                       "foreignField": "OrderID", "as": "Items"}}]}}]))
        if s in ("S2", "S3"):
            return list(db.customers.aggregate([
                {"$match": {"CustomerID": cid}},
                {"$lookup": {"from": "orders", "localField": "CustomerID",
                             "foreignField": "CustomerID", "as": "Orders"}}]))
        return db.customers.find_one({"CustomerID": cid})

    def q3(self, oid):
        s, db = self.sid, self.db
        if s == "S1":
            return list(db.orders.aggregate([
                {"$match": {"OrderID": oid}},
                {"$lookup": {"from": "orderItems", "localField": "OrderID",
                             "foreignField": "OrderID", "as": "Items",
                             "pipeline": [{"$lookup": {"from": "products", "localField": "ProductID",
                                                       "foreignField": "ProductID", "as": "Product"}}]}}]))
        if s == "S2":
            return list(db.orders.aggregate([
                {"$match": {"OrderID": oid}},
                {"$lookup": {"from": "products", "localField": "Items.ProductID",
                             "foreignField": "ProductID", "as": "Products"}}]))
        if s == "S4":
            return list(db.customers.aggregate([
                {"$match": {"Orders.OrderID": oid}},
                {"$unwind": "$Orders"},
                {"$match": {"Orders.OrderID": oid}},
                {"$lookup": {"from": "products", "localField": "Orders.Items.ProductID",
                             "foreignField": "ProductID", "as": "Products"}}]))
        if s == "S3":
            return db.orders.find_one({"OrderID": oid})
        return db.customers.find_one({"Orders.OrderID": oid}, {"CustomerID": 1, "Orders.$": 1})

    # ---- writes
    def q4(self, oid, iid, qty, track=True):
        price = self.cat.products[self.cat.item[(oid, iid)]["ProductID"]]["Price"]
        subtotal = round(price * qty, 2)
        if track:
            with self.lock:
                self.touched_items.add((oid, iid))
        s, db = self.sid, self.db
        if s == "S1":
            return db.orderItems.update_one({"OrderID": oid, "OrderItemID": iid},
                                            {"$set": {"Quantity": qty, "Subtotal": subtotal}})
        if s in ("S2", "S3"):
            return db.orders.update_one({"OrderID": oid, "Items.OrderItemID": iid},
                                        {"$set": {"Items.$.Quantity": qty, "Items.$.Subtotal": subtotal}})
        return db.customers.update_one(
            {"Orders.OrderID": oid},
            {"$set": {"Orders.$[o].Items.$[i].Quantity": qty, "Orders.$[o].Items.$[i].Subtotal": subtotal}},
            array_filters=[{"o.OrderID": oid}, {"i.OrderItemID": iid}])

    def q5(self, cid, product_ids, qtys):
        with self.lock:
            n = next(self.new_ids)
        oid = f"B{n:07d}"
        with_snapshot = self.sid in ("S3", "S5")
        items = []
        for k, (pid, qty) in enumerate(zip(product_ids, qtys), 1):
            p = self.cat.products[pid]
            it = {"OrderItemID": f"{oid}-{k}", "ProductID": pid, "Quantity": qty,
                  "Subtotal": round(p["Price"] * qty, 2)}
            if with_snapshot:
                it.update({"ProductName": p["ProductName"], "Category": p["Category"], "Price": p["Price"]})
            items.append(it)
        order = {"OrderID": oid, "OrderDate": datetime(2026, 1, 1), "Status": "Pending", "_bench": True}
        s, db = self.sid, self.db
        if s == "S1":
            db.orders.insert_one({**order, "CustomerID": cid})
            db.orderItems.insert_many([{**it, "OrderID": oid, "_bench": True} for it in items])
        elif s in ("S2", "S3"):
            db.orders.insert_one({**order, "CustomerID": cid, "Items": items})
        else:
            db.customers.update_one({"CustomerID": cid}, {"$push": {"Orders": {**order, "Items": items}}})
        return oid

    def q6(self, pid, name, track=True):
        if track:
            with self.lock:
                self.touched_products.add(pid)
        db = self.db
        res = db.products.update_one({"ProductID": pid}, {"$set": {"ProductName": name}})
        if self.sid == "S3":
            db.orders.update_many({"Items.ProductID": pid}, {"$set": {"Items.$[i].ProductName": name}},
                                  array_filters=[{"i.ProductID": pid}])
        elif self.sid == "S5":
            db.customers.update_many({"Orders.Items.ProductID": pid},
                                     {"$set": {"Orders.$[].Items.$[i].ProductName": name}},
                                     array_filters=[{"i.ProductID": pid}])
        return res

    # ---- random operation for the benchmark
    def random_op(self, qid, rng):
        cat = self.cat
        if qid == "Q1":
            return self.q1(rng.choice(cat.order_ids))
        if qid == "Q2":
            return self.q2(rng.choice(cat.customer_ids))
        if qid == "Q3":
            return self.q3(rng.choice(cat.order_ids))
        if qid == "Q4":
            oid = rng.choice(cat.order_ids)
            return self.q4(oid, rng.choice(cat.items_by_order[oid]), rng.randint(1, 10))
        if qid == "Q5":
            return self.q5(rng.choice(cat.customer_ids), rng.sample(cat.product_ids, 3),
                           [rng.randint(1, 5) for _ in range(3)])
        pid = rng.choice(cat.product_ids)
        return self.q6(pid, f"{cat.products[pid]['ProductName']} rev{rng.randint(1, 999999)}")

    # ---- restore the loaded state
    def cleanup(self):
        s, db = self.sid, self.db
        if s == "S1":
            db.orders.delete_many({"_bench": True})
            db.orderItems.delete_many({"_bench": True})
        elif s in ("S2", "S3"):
            db.orders.delete_many({"_bench": True})
        else:
            db.customers.update_many({"Orders._bench": True}, {"$pull": {"Orders": {"_bench": True}}})
        for oid, iid in self.touched_items:
            self.q4(oid, iid, self.cat.item[(oid, iid)]["Quantity"], track=False)
        for pid in self.touched_products:
            self.q6(pid, self.cat.products[pid]["ProductName"], track=False)
        self.touched_items.clear()
        self.touched_products.clear()


# ---------------------------------------------------------------- normalised results for checks
def norm_items(sid, res, cat=None, with_product=False):
    """Turn a Q1/Q3 result into a sorted list of comparable tuples."""
    if res is None or res == []:
        return None
    if sid == "S1":
        doc = res[0]
        items = doc["Items"]
        prods = None
    elif sid in ("S2", "S3"):
        doc = res[0] if isinstance(res, list) else res
        items, prods = doc["Items"], doc.get("Products")
    else:
        doc = res[0] if isinstance(res, list) else res
        order = doc["Orders"] if isinstance(doc["Orders"], dict) else doc["Orders"][0]
        items, prods = order["Items"], doc.get("Products")
    out = []
    for it in items:
        t = (it["OrderItemID"], it["ProductID"], it["Quantity"], it["Subtotal"])
        if with_product:
            if "Product" in it:
                p = it["Product"][0]
            elif prods is not None:
                p = next(x for x in prods if x["ProductID"] == it["ProductID"])
            else:
                p = it
            t += (p["ProductName"], p["Price"])
        out.append(t)
    return sorted(out)


def norm_customer(sid, res):
    doc = res[0] if isinstance(res, list) else res
    orders = sorted((o["OrderID"], len(o["Items"])) for o in doc["Orders"])
    return doc["Name"], orders


def verify(ops_by_schema, cat, n_samples=25):
    rng = random.Random(SEED)
    lines, ok = [], True

    def check(label, values):
        nonlocal ok
        same = all(v == values["S1"] for v in values.values())
        ok &= same
        if not same:
            lines.append(f"FAIL {label}: " + "; ".join(f"{k}={v}" for k, v in values.items()))
        return same

    passed = {"Q1": 0, "Q2": 0, "Q3": 0}
    for _ in range(n_samples):
        oid, cid = rng.choice(cat.order_ids), rng.choice(cat.customer_ids)
        passed["Q1"] += check(f"Q1 {oid}", {s: norm_items(s, o.q1(oid)) for s, o in ops_by_schema.items()})
        passed["Q2"] += check(f"Q2 {cid}", {s: norm_customer(s, o.q2(cid)) for s, o in ops_by_schema.items()})
        passed["Q3"] += check(f"Q3 {oid}", {s: norm_items(s, o.q3(oid), with_product=True)
                                            for s, o in ops_by_schema.items()})
    for q, n in passed.items():
        lines.append(f"{'PASS' if n == n_samples else 'FAIL'} {q}: identical result in all schemas "
                     f"for {n}/{n_samples} random targets")

    # Writes: apply the same write in every schema and read it back
    oid = rng.choice(cat.order_ids)
    iid = cat.items_by_order[oid][0]
    for o in ops_by_schema.values():
        o.q4(oid, iid, 7)
    r = check("Q4 read-back", {s: norm_items(s, o.q1(oid)) for s, o in ops_by_schema.items()})
    item_q = next(t for t in norm_items("S1", ops_by_schema["S1"].q1(oid)) if t[0] == iid)
    r &= item_q[2] == 7
    lines.append(f"{'PASS' if r else 'FAIL'} Q4: quantity update visible and identical in all schemas")

    cid = rng.choice(cat.customer_ids)
    pids = rng.sample(cat.product_ids, 3)
    new_oid = {s: o.q5(cid, pids, [1, 2, 3]) for s, o in ops_by_schema.items()}
    r = check("Q5 read-back", {s: [t[1:] for t in (norm_items(s, o.q1(new_oid[s])) or [])]
                               for s, o in ops_by_schema.items()})
    lines.append(f"{'PASS' if r else 'FAIL'} Q5: inserted order readable with the same 3 items in all schemas")

    # Integrity of denormalised copies: rename a product, then every read must show the new name
    pid = cat.item[(oid, iid)]["ProductID"]
    for o in ops_by_schema.values():
        o.q6(pid, "INTEGRITY CHECK NAME")
    names = {s: sorted({t[4] for t in norm_items(s, o.q3(oid), with_product=True) if t[1] == pid})
             for s, o in ops_by_schema.items()}
    r = check("Q6 propagation", names) and names["S1"] == ["INTEGRITY CHECK NAME"]
    lines.append(f"{'PASS' if r else 'FAIL'} Q6: renamed product shown with the new name in all schemas "
                 "(denormalised copies in S3/S5 updated)")
    stale = {}
    for s in ("S3", "S5"):
        db = ops_by_schema[s].db
        if s == "S3":
            stale[s] = db.orders.count_documents({"Items": {"$elemMatch": {
                "ProductID": pid, "ProductName": {"$ne": "INTEGRITY CHECK NAME"}}}})
        else:
            stale[s] = db.customers.count_documents({"Orders.Items": {"$elemMatch": {
                "ProductID": pid, "ProductName": {"$ne": "INTEGRITY CHECK NAME"}}}})
    r = all(v == 0 for v in stale.values())
    ok &= r
    lines.append(f"{'PASS' if r else 'FAIL'} Q6: stale product copies left after rename: {stale}")

    for o in ops_by_schema.values():
        o.cleanup()
    r = check("restore", {s: norm_items(s, o.q3(oid), with_product=True) for s, o in ops_by_schema.items()})
    expected = sorted((i, cat.item[(oid, i)]["ProductID"], cat.item[(oid, i)]["Quantity"],
                       cat.item[(oid, i)]["Subtotal"], cat.products[cat.item[(oid, i)]["ProductID"]]["ProductName"],
                       cat.products[cat.item[(oid, i)]["ProductID"]]["Price"]) for i in cat.items_by_order[oid])
    r &= norm_items("S1", ops_by_schema["S1"].q3(oid), with_product=True) == expected
    r &= all(o.q1(new_oid[s]) in (None, []) for s, o in ops_by_schema.items())
    ok &= r
    lines.append(f"{'PASS' if r else 'FAIL'} cleanup: test order removed, item and product restored to loaded values")
    return ok, lines


# ---------------------------------------------------------------- benchmark runner
def run_closed_loop(ops, mix, clients, duration, warmup, seed):
    qids = [q for q in QIDS if mix.get(q, 0) > 0]
    weights = [mix[q] for q in qids]
    stop = threading.Event()
    record = threading.Event()
    per_thread = [[] for _ in range(clients)]
    errors = [0] * clients
    first_error = []

    def worker(tid):
        rng = random.Random(seed * 1000 + tid)
        out = per_thread[tid]
        while not stop.is_set():
            q = rng.choices(qids, weights)[0]
            t0 = time.perf_counter()
            try:
                ops.random_op(q, rng)
            except Exception as e:  # count and continue; reported in the CSV
                errors[tid] += 1
                if not first_error:
                    first_error.append(f"{q}: {e!r}")
                continue
            if record.is_set():
                out.append((q, (time.perf_counter() - t0) * 1000))

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(clients)]
    for t in threads:
        t.start()
    time.sleep(warmup)
    record.set()
    t_start = time.perf_counter()
    time.sleep(duration)
    record.clear()
    elapsed = time.perf_counter() - t_start
    stop.set()
    for t in threads:
        t.join()
    samples = [s for lst in per_thread for s in lst]
    return samples, elapsed, sum(errors), (first_error[0] if first_error else "")


def settle(client, pause=SETTLE_SECONDS):
    """Flush dirty data to disk so writes from one run do not slow down the next run."""
    client.admin.command("fsync")
    time.sleep(pause)


def stats(lat):
    a = np.asarray(lat)
    return (round(float(a.mean()), 4), round(float(np.percentile(a, 50)), 4),
            round(float(np.percentile(a, 95)), 4), round(float(np.percentile(a, 99)), 4))


def write_rows(path, header, new_rows, size):
    kept = []
    if path.is_file():
        with open(path, newline="", encoding="utf-8-sig") as f:
            kept = [r for r in csv.DictReader(f) if int(r["Dataset_Orders"]) != size]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=header)
        w.writeheader()
        w.writerows(kept + new_rows)


def main():
    ap = argparse.ArgumentParser(description="Mixed-workload benchmark for schemas S1-S5")
    ap.add_argument("--workloads", nargs="*", default=list(WORKLOADS))
    ap.add_argument("--clients", nargs="*", type=int, default=[1, 4, 8])
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--duration", type=float, default=8.0,
                    help="measured seconds per schema per repetition (split into slices)")
    ap.add_argument("--slices", type=int, default=4, help="interleaved slices per repetition")
    ap.add_argument("--warmup", type=float, default=0.5, help="unrecorded seconds before each slice")
    ap.add_argument("--verify-only", action="store_true")
    args = ap.parse_args()

    client = MongoClient(MONGO_URI, maxPoolSize=64)
    n = client[DB_NAMES["S1"]].orders.count_documents({})
    sizes = {s: client[d].customers.count_documents({}) for s, d in DB_NAMES.items()}
    if len(set(sizes.values())) != 1 or n != sizes["S1"]:
        raise RuntimeError(f"Schema databases hold different sizes {sizes}; rerun load_schemas.py")
    print(f"Dataset: {n:,} orders. Building in-memory catalogue...")
    cat = Catalog(n)
    ops_by_schema = {s: SchemaOps(s, client[d], cat) for s, d in DB_NAMES.items()}
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    ok, lines = verify(ops_by_schema, cat)
    settle(client)
    report = [f"Correctness and integrity checks, {n:,} orders, {datetime.now():%Y-%m-%d %H:%M}"] + lines
    (OUT_DIR / f"verification_{n}.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    if not ok:
        raise SystemExit("Verification failed; benchmark not run.")
    if args.verify_only:
        return

    storage = []
    for s, d in DB_NAMES.items():
        st = client[d].command("dbStats")
        storage.append({"Dataset_Orders": n, "Schema": s,
                        "Data_MB": round(st["dataSize"] / 1024 ** 2, 4),
                        "Index_MB": round(st["indexSize"] / 1024 ** 2, 4),
                        "Total_MB": round((st["dataSize"] + st["indexSize"]) / 1024 ** 2, 4)})

    run_rows, query_rows = [], []
    schemas = list(DB_NAMES)
    total = len(args.workloads) * len(args.clients) * args.reps * len(schemas)
    slice_s = args.duration / args.slices
    done = 0
    for wl in args.workloads:
        for c in args.clients:
            for rep in range(1, args.reps + 1):
                # Interleave: each schema's measured time is split into slices and the
                # schemas take turns, with the order rotated per slice and repetition, so
                # background load and checkpoints spread evenly over all schemas.
                acc = {s: {"samples": [], "elapsed": 0.0, "errors": 0, "msg": ""} for s in schemas}
                for k in range(args.slices):
                    shift = (rep - 1 + k) % len(schemas)
                    for s in schemas[shift:] + schemas[:shift]:
                        seed = SEED + rep * 1000 + k * 10 + c
                        samples, elapsed, errs, err_msg = run_closed_loop(
                            ops_by_schema[s], WORKLOADS[wl], c, slice_s, args.warmup, seed)
                        ops_by_schema[s].cleanup()  # every slice starts from the loaded state
                        a = acc[s]
                        a["samples"] += samples
                        a["elapsed"] += elapsed
                        a["errors"] += errs
                        a["msg"] = a["msg"] or err_msg
                    settle(client, SETTLE_SECONDS / 4)
                mem = client.admin.command("serverStatus")["mem"].get("resident", "")
                for s in schemas:
                    samples, elapsed = acc[s]["samples"], acc[s]["elapsed"]
                    errs, err_msg = acc[s]["errors"], acc[s]["msg"]
                    lat = [x[1] for x in samples]
                    mean, p50, p95, p99 = stats(lat)
                    run_rows.append({"Dataset_Orders": n, "Schema": s, "Workload": wl, "Clients": c,
                                     "Rep": rep, "Duration_s": round(elapsed, 3), "Ops": len(lat),
                                     "Errors": errs, "Throughput_ops_s": round(len(lat) / elapsed, 2),
                                     "Mean_ms": mean, "P50_ms": p50, "P95_ms": p95, "P99_ms": p99,
                                     "Mongod_Resident_MB": mem})
                    for q in QIDS:
                        ql = [x[1] for x in samples if x[0] == q]
                        if ql:
                            qm, _, qp95, _ = stats(ql)
                            query_rows.append({"Dataset_Orders": n, "Schema": s, "Workload": wl,
                                               "Clients": c, "Rep": rep, "Query": q, "Ops": len(ql),
                                               "Mean_ms": qm, "P95_ms": qp95})
                    done += 1
                    print(f"[{done}/{total}] {n:,} {wl:11s} clients={c} rep={rep} {s}: "
                          f"{len(lat) / elapsed:8.1f} ops/s | p95 {p95:8.2f} ms | errors {errs}"
                          + (f" ({err_msg})" if err_msg else ""), flush=True)

    write_rows(OUT_DIR / "workload_runs.csv", list(run_rows[0]), run_rows, n)
    write_rows(OUT_DIR / "workload_queries.csv", list(query_rows[0]), query_rows, n)
    write_rows(OUT_DIR / "storage.csv", list(storage[0]), storage, n)
    print(f"\nDone. Results written to {OUT_DIR}")


if __name__ == "__main__":
    main()
