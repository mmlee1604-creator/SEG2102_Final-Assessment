import csv
import time
import statistics
import os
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

    # Phase B: Measured runs (30 repetitions) -- FIXED INDENTATION HERE
    times_ms = []
    for _ in range(MEASURED_RUNS):
        start = time.perf_counter()
        operation_fn()
        end = time.perf_counter()
        times_ms.append((end - start) * 1000)
        if cleanup_fn:
            cleanup_fn()

    # Return all 5 required statistical metrics -- FIXED INDENTATION HERE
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
    target_customer_id = sample_order["CustomerID"]
    target_product_id = sample_order[EMBEDDED_ARRAY_FIELD][0]["ProductID"]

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
            lambda: db_emb.orders.update_one(
                {"OrderID": target_order_id, f"{EMBEDDED_ARRAY_FIELD}.ProductID": target_product_id},
                {"$set": {f"{EMBEDDED_ARRAY_FIELD}.$.Quantity": 5}}
            ),
            None,
        ),
        (
            "E3_Update_Item_Quantity",
            "Referenced",
            ref_total_mb,
            lambda: db_ref[REF_ITEMS_COL].update_one(
                {"OrderID": target_order_id, "ProductID": target_product_id},
                {"$set": {"Quantity": 5}}
            ),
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
                "OrderDate": "2025-12-01",
                "Status": "Pending",
                EMBEDDED_ARRAY_FIELD: [
                    {"OrderItemID": "I999997", "ProductID": "P0001", "Quantity": 1, "Subtotal": 50.00},
                    {"OrderItemID": "I999998", "ProductID": "P0002", "Quantity": 2, "Subtotal": 100.00},
                    {"OrderItemID": "I999999", "ProductID": "P0003", "Quantity": 1, "Subtotal": 75.00},
                ]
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
                    "OrderDate": "2025-12-01",
                    "Status": "Pending",
                }),
                db_ref[REF_ITEMS_COL].insert_many([
                    {"OrderItemID": "I999997", "OrderID": "O99999", "ProductID": "P0001", "Quantity": 1, "Subtotal": 50.00},
                    {"OrderItemID": "I999998", "OrderID": "O99999", "ProductID": "P0002", "Quantity": 2, "Subtotal": 100.00},
                    {"OrderItemID": "I999999", "OrderID": "O99999", "ProductID": "P0003", "Quantity": 1, "Subtotal": 75.00},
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

    with open(OUTPUT_CSV, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(kept_rows + new_rows)

    print(f"\nDone! Results saved to {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
