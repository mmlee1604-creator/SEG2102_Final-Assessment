import csv
import itertools
import time
import statistics
import os
from datetime import datetime
from pathlib import Path
from pymongo import MongoClient

# CONFIGURATION VARIABLES
MONGO_URI = "mongodb://localhost:27017/"
EMBEDDED_DB = "ecommerce_embedded"
REFERENCED_DB = "ecommerce_referenced"

EMBEDDED_ARRAY_FIELD = "OrderItems"
REF_ITEMS_COL = "orderItems"

WARMUP_RUNS = 5
MEASURED_RUNS = 30

ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_CSV = ROOT_DIR / "results" / "benchmark_results.csv"


# HELPER FUNCTIONS
def ensure_indexes(db_emb, db_ref):
    """Create matching indexes for both databases so that comparisons are fair."""
    db_emb.orders.create_index("OrderID")
    db_emb.orders.create_index("CustomerID")

    db_ref.orders.create_index("OrderID")
    db_ref.orders.create_index("CustomerID")
    db_ref[REF_ITEMS_COL].create_index("OrderID")
    db_ref[REF_ITEMS_COL].create_index("ProductID")


def get_storage_stats_mb(db):
    """Queries MongoDB for database disk usage and converts bytes to Megabytes (MB)."""
    stats = db.command("dbStats")
    data_mb = stats.get("dataSize", 0) / (1024 * 1024)
    index_mb = stats.get("indexSize", 0) / (1024 * 1024)
    return round(data_mb, 4), round(index_mb, 4), round(data_mb + index_mb, 4)


def run_benchmark(operation_fn, cleanup_fn=None):
    """Runs warm-up iterations, times 30 measured runs in ms, and computes statistics."""
    # Phase A: Warm-up runs (not recorded)
    for _ in range(WARMUP_RUNS):
        operation_fn()
        if cleanup_fn:
            cleanup_fn()

    # Phase B: Measured runs (30 repetitions)
    times_ms = []
    for _ in range(MEASURED_RUNS):
        start = time.perf_counter()
        operation_fn()
        end = time.perf_counter()
        times_ms.append((end - start) * 1000)
        if cleanup_fn:
            cleanup_fn()

    # Return all 5 required statistical metrics
    return {
        "avg_ms": round(statistics.mean(times_ms), 4),
        "median_ms": round(statistics.median(times_ms), 4),
        "min_ms": round(min(times_ms), 4),
        "max_ms": round(max(times_ms), 4),
        "std_dev_ms": round(statistics.stdev(times_ms), 4),
    }


# EXECUTE BENCHMARKS
def main():
    client = MongoClient(MONGO_URI)
    db_emb = client[EMBEDDED_DB]
    db_ref = client[REFERENCED_DB]

    ensure_indexes(db_emb, db_ref)

    dataset_size = db_emb.orders.count_documents({})
    print(f"Running benchmarks on dataset size of {dataset_size:,} orders...")

    # Fetch one real order from the database to get valid test IDs (Fixed "O00500")
    sample_order = db_emb.orders.find_one({"OrderID": "O00500"}) or db_emb.orders.find_one()
    target_order_id = sample_order["OrderID"]

    # E2 target: the customer with the most orders (ties broken by lowest CustomerID),
    # so E2 reads several orders instead of repeating E1's single-order read
    top_customer = next(db_emb.orders.aggregate([
        {"$group": {"_id": "$CustomerID", "n": {"$sum": 1}}},
        {"$sort": {"n": -1, "_id": 1}},
        {"$limit": 1},
    ]))
    target_customer_id, target_customer_orders = top_customer["_id"], top_customer["n"]
    print(f"E2 target customer: {target_customer_id} ({target_customer_orders} orders)")

    target_item = sample_order[EMBEDDED_ARRAY_FIELD][0]
    target_product_id = target_item["ProductID"]
    original_qty, original_subtotal = target_item["Quantity"], target_item["Subtotal"]
    target_price = db_emb.products.find_one({"ProductID": target_product_id})["Price"]

    # E3 cycles through quantities 1..10 so every run writes a value different from the
    # current one (a $set to the same value is a no-op). Subtotal is updated with it.
    def e3_next_values(qty_cycle):
        qty = next(qty_cycle)
        return qty, round(target_price * qty, 2)

    emb_qty_cycle = itertools.cycle(range(1, 11))
    ref_qty_cycle = itertools.cycle(range(1, 11))

    def e3_update_embedded():
        qty, subtotal = e3_next_values(emb_qty_cycle)
        return db_emb.orders.update_one(
            {"OrderID": target_order_id, f"{EMBEDDED_ARRAY_FIELD}.ProductID": target_product_id},
            {"$set": {f"{EMBEDDED_ARRAY_FIELD}.$.Quantity": qty,
                      f"{EMBEDDED_ARRAY_FIELD}.$.Subtotal": subtotal}}
        )

    def e3_update_referenced():
        qty, subtotal = e3_next_values(ref_qty_cycle)
        return db_ref[REF_ITEMS_COL].update_one(
            {"OrderID": target_order_id, "ProductID": target_product_id},
            {"$set": {"Quantity": qty, "Subtotal": subtotal}}
        )

    def e3_restore():
        """Put the E3 target item back to its original Quantity and Subtotal."""
        db_emb.orders.update_one(
            {"OrderID": target_order_id, f"{EMBEDDED_ARRAY_FIELD}.ProductID": target_product_id},
            {"$set": {f"{EMBEDDED_ARRAY_FIELD}.$.Quantity": original_qty,
                      f"{EMBEDDED_ARRAY_FIELD}.$.Subtotal": original_subtotal}}
        )
        db_ref[REF_ITEMS_COL].update_one(
            {"OrderID": target_order_id, "ProductID": target_product_id},
            {"$set": {"Quantity": original_qty, "Subtotal": original_subtotal}}
        )

    # E4 test items: Subtotal = Product.Price x Quantity, using the real product prices
    e4_lines = [("I999997", "P0001", 1), ("I999998", "P0002", 2), ("I999999", "P0003", 1)]
    e4_prices = {
        p["ProductID"]: p["Price"]
        for p in db_emb.products.find({"ProductID": {"$in": [pid for _, pid, _ in e4_lines]}})
    }
    e4_items = [
        {"OrderItemID": item_id, "ProductID": pid, "Quantity": qty,
         "Subtotal": round(e4_prices[pid] * qty, 2)}
        for item_id, pid, qty in e4_lines
    ]

    # Measure database storage sizes in MB for both models
    emb_data_mb, emb_idx_mb, emb_total_mb = get_storage_stats_mb(db_emb)
    ref_data_mb, ref_idx_mb, ref_total_mb = get_storage_stats_mb(db_ref)

    # Four experiments testing read, update and write performance across both Embedded and Referenced Models
    experiments = [
        # --- E1: Retrieve 1 order along with all its items ---
        (
            "E1_Read_Single_Order",
            "Embedded",
            emb_total_mb,
            lambda: db_emb.orders.find_one({"OrderID": target_order_id}),
            None,
        ),
        (
            "E1_Read_Single_Order",
            "Referenced",
            ref_total_mb,
            lambda: list(db_ref.orders.aggregate([
                {"$match": {"OrderID": target_order_id}},
                {"$lookup": {
                    "from": REF_ITEMS_COL,
                    "localField": "OrderID",
                    "foreignField": "OrderID",
                    "as": "items"
                }}
            ])),
            None,
        ),

        # --- E2: Retrieve all orders belonging to 1 customer ---
        (
            "E2_Read_Customer_Orders",
            "Embedded",
            emb_total_mb,
            lambda: list(db_emb.orders.find({"CustomerID": target_customer_id})),
            None,
        ),
        (
            "E2_Read_Customer_Orders",
            "Referenced",
            ref_total_mb,
            lambda: list(db_ref.orders.aggregate([
                {"$match": {"CustomerID": target_customer_id}},
                {"$lookup": {
                    "from": REF_ITEMS_COL,
                    "localField": "OrderID",
                    "foreignField": "OrderID",
                    "as": "items"
                }}
            ])),
            None,
        ),

        # --- E3: Update the quantity of a specific order item ---
        (
            "E3_Update_Item_Quantity",
            "Embedded",
            emb_total_mb,
            e3_update_embedded,
            None,
        ),
        (
            "E3_Update_Item_Quantity",
            "Referenced",
            ref_total_mb,
            e3_update_referenced,
            None,
        ),

        # --- E4: Insert a new order with 3 items ---
        (
            "E4_Insert_Order_With_Items",
            "Embedded",
            emb_total_mb,
            lambda: db_emb.orders.insert_one({
                "OrderID": "O99999",
                "CustomerID": target_customer_id,
                "OrderDate": datetime(2025, 12, 1),
                "Status": "Pending",
                EMBEDDED_ARRAY_FIELD: [dict(item) for item in e4_items],
            }),
            lambda: db_emb.orders.delete_one({"OrderID": "O99999"}),
        ),
        (
            "E4_Insert_Order_With_Items",
            "Referenced",
            ref_total_mb,
            lambda: (
                db_ref.orders.insert_one({
                    "OrderID": "O99999",
                    "CustomerID": target_customer_id,
                    "OrderDate": datetime(2025, 12, 1),
                    "Status": "Pending",
                }),
                db_ref[REF_ITEMS_COL].insert_many([
                    {"OrderItemID": item["OrderItemID"], "OrderID": "O99999",
                     **{k: v for k, v in item.items() if k != "OrderItemID"}}
                    for item in e4_items
                ])
            ),
            lambda: (
                db_ref.orders.delete_one({"OrderID": "O99999"}),
                db_ref[REF_ITEMS_COL].delete_many({"OrderID": "O99999"})
            ),
        ),
    ]

    # Ensure the results/ folder exists before saving CSV
    os.makedirs(OUTPUT_CSV.parent, exist_ok=True)
    file_exists = OUTPUT_CSV.is_file()

    fieldnames = [
        "Dataset_Orders", "Experiment", "Model", "Storage_Total_MB",
        "avg_ms", "median_ms", "min_ms", "max_ms", "std_dev_ms"
    ]

    # Keep results from other dataset sizes (E5) and replace any earlier rows for this size,
    # so rerunning a size never leaves duplicate rows in the CSV
    kept_rows = []
    if file_exists:
        with open(OUTPUT_CSV, newline="", encoding="utf-8-sig") as f:
            kept_rows = [r for r in csv.DictReader(f) if int(r["Dataset_Orders"]) != dataset_size]

    new_rows = []
    try:
        for exp_name, model_name, storage_mb, op_fn, clean_fn in experiments:
            metrics = run_benchmark(op_fn, clean_fn)
            new_rows.append({
                "Dataset_Orders": dataset_size,
                "Experiment": exp_name,
                "Model": model_name,
                "Storage_Total_MB": storage_mb,
                **metrics,
            })
            print(f"[{dataset_size:,}] {exp_name} | {model_name:10s} -> Avg: {metrics['avg_ms']} ms | Storage: {storage_mb} MB")
    finally:
        # Leave the databases as they were loaded, even if a run fails part-way
        e3_restore()
        db_emb.orders.delete_one({"OrderID": "O99999"})
        db_ref.orders.delete_one({"OrderID": "O99999"})
        db_ref[REF_ITEMS_COL].delete_many({"OrderID": "O99999"})

    with open(OUTPUT_CSV, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(kept_rows + new_rows)

    print(f"\nDone! Results saved to {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
