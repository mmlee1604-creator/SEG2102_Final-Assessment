"""Load the five schema alternatives S1-S5 into separate MongoDB databases.

Run from the project root:  python scripts/load_schemas.py --orders 50000
Databases: srank_s1 ... srank_s5 (each is dropped and reloaded).

The data is generated in memory with the same functions and seed as
generate_dataset.py, so dataset/ and the ecommerce_embedded / ecommerce_referenced
databases used by benchmark.py are not touched. At 50,000 orders the data is
identical to dataset/*.json.

Wait for this script to finish before starting another load or a benchmark.
"""
import argparse
import random
import sys
from datetime import datetime
from pathlib import Path

from pymongo import MongoClient, ASCENDING

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_dataset as gen  # noqa: E402

MONGO_URI = "mongodb://localhost:27017/"
DB_NAMES = {f"S{i}": f"srank_s{i}" for i in range(1, 6)}
BATCH = 5_000


def build_data(n_orders):
    """Same generator and seed as generate_dataset.py; returns plain Python lists."""
    gen.N_CUSTOMERS, gen.N_ORDERS, gen.N_ITEMS = n_orders, n_orders, 4 * n_orders
    random.seed(gen.SEED)
    customers = gen.make_customers()
    products = gen.make_products()
    orders = gen.make_orders(customers)
    items = gen.make_items(orders, products)
    gen.validate(customers, products, orders, items)
    for o in orders:
        o["OrderDate"] = datetime.fromisoformat(o["OrderDate"])
    return customers, products, orders, items


def snapshot(product):
    return {"ProductName": product["ProductName"], "Category": product["Category"],
            "Price": product["Price"]}


def build_documents(customers, products, orders, items):
    """Returns {schema: {collection: [documents]}}."""
    prod = {p["ProductID"]: p for p in products}
    items_by_order = {}
    for it in items:
        items_by_order.setdefault(it["OrderID"], []).append(it)

    def item_doc(it, with_product):
        d = {"OrderItemID": it["OrderItemID"], "ProductID": it["ProductID"],
             "Quantity": it["Quantity"], "Subtotal": it["Subtotal"]}
        if with_product:
            d.update(snapshot(prod[it["ProductID"]]))
        return d

    def order_doc(o, with_product, with_customer_id=True):
        d = {"OrderID": o["OrderID"], "OrderDate": o["OrderDate"], "Status": o["Status"]}
        if with_customer_id:
            d["CustomerID"] = o["CustomerID"]
        d["Items"] = [item_doc(it, with_product) for it in items_by_order[o["OrderID"]]]
        return d

    def customers_with_orders(with_product):
        by_cust = {}
        for o in orders:
            by_cust.setdefault(o["CustomerID"], []).append(order_doc(o, with_product, False))
        return [{**c, "Orders": by_cust.get(c["CustomerID"], [])} for c in customers]

    return {
        "S1": {"customers": customers, "products": products,
               "orders": orders, "orderItems": items},
        "S2": {"customers": customers, "products": products,
               "orders": [order_doc(o, False) for o in orders]},
        "S3": {"customers": customers, "products": products,
               "orders": [order_doc(o, True) for o in orders]},
        "S4": {"products": products, "customers": customers_with_orders(False)},
        "S5": {"products": products, "customers": customers_with_orders(True)},
    }


# Indexes each schema needs for Q1-Q6 (see workload_benchmark.py)
INDEXES = {
    "S1": {"customers": [("CustomerID", True)], "products": [("ProductID", True)],
           "orders": [("OrderID", True), ("CustomerID", False)],
           "orderItems": [("OrderID", False), ("ProductID", False)]},
    "S2": {"customers": [("CustomerID", True)], "products": [("ProductID", True)],
           "orders": [("OrderID", True), ("CustomerID", False)]},
    "S3": {"customers": [("CustomerID", True)], "products": [("ProductID", True)],
           "orders": [("OrderID", True), ("CustomerID", False), ("Items.ProductID", False)]},
    "S4": {"products": [("ProductID", True)],
           "customers": [("CustomerID", True), ("Orders.OrderID", False)]},
    "S5": {"products": [("ProductID", True)],
           "customers": [("CustomerID", True), ("Orders.OrderID", False),
                         ("Orders.Items.ProductID", False)]},
}


def create_indexes(db, sid):
    for coll, specs in INDEXES[sid].items():
        for field, unique in specs:
            db[coll].create_index([(field, ASCENDING)], unique=unique)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--orders", type=int, default=50_000)
    ap.add_argument("--schemas", nargs="*", default=list(DB_NAMES))
    args = ap.parse_args()

    customers, products, orders, items = build_data(args.orders)
    docs = build_documents(customers, products, orders, items)
    client = MongoClient(MONGO_URI)
    for sid in args.schemas:
        name = DB_NAMES[sid]
        client.drop_database(name)
        db = client[name]
        for coll, rows in docs[sid].items():
            for i in range(0, len(rows), BATCH):
                db[coll].insert_many([dict(r) for r in rows[i:i + BATCH]], ordered=False)
        create_indexes(db, sid)
        counts = {c: db[c].count_documents({}) for c in docs[sid]}
        expected = {c: len(r) for c, r in docs[sid].items()}
        if counts != expected:
            raise RuntimeError(f"{name}: counts {counts} != expected {expected}")
        stats = db.command("dbStats")
        mb = (stats["dataSize"] + stats["indexSize"]) / 1024 ** 2
        print(f"{sid} -> {name}: {counts} | {mb:.2f} MB (data + indexes)")
    print(f"Loaded {args.orders:,} orders into {len(args.schemas)} schema databases.")


if __name__ == "__main__":
    main()
