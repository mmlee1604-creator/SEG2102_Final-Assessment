'''Drops previous records and reloads new datasets in both embedded and referenced models to test different dataset sizes (scalability)

Run from the project root: python scripts/load_data.py
'''
import json
from pathlib import Path
from pymongo import MongoClient

MONGO_URI = "mongodb://localhost:27017/"
ROOT_DIR = Path(__file__).resolve().parent.parent
DATASET_DIR = ROOT_DIR / "dataset"

def load_json(filename):
    with open(DATASET_DIR / filename, "r", encoding="utf-8") as f:
        return json.load(f)

def main():
    client = MongoClient(MONGO_URI)

    # Load generated JSON files from dataset
    customers = load_json("customers.json")
    products = load_json("products.json")
    orders = load_json("orders.json")
    order_items = load_json("orderItems.json")

    # Reset and populate REFERENCED database
    client.drop_database("ecommerce_referenced")
    db_ref = client["ecommerce_referenced"]
    db_ref.customers.insert_many(customers)
    db_ref.products.insert_many(products)
    db_ref.orders.insert_many(orders)
    db_ref.orderItems.insert_many(order_items)

    # Group orderItems by OrderID for the EMBEDDED database
    items_by_order = {}
    for item in order_items:
        oid = item["OrderID"]
        # insert_many above added an _id to each item dict; embedded items must not carry it
        item_copy = {k: v for k, v in item.items() if k not in ("OrderID", "_id")}
        items_by_order.setdefault(oid, []).append(item_copy)

    embedded_orders = []
    for order in orders:
        order_doc = dict(order)
        order_doc["OrderItems"] = items_by_order.get(order["OrderID"], [])
        embedded_orders.append(order_doc)

    # Reset and populate EMBEDDED database
    client.drop_database("ecommerce_embedded")
    db_emb = client["ecommerce_embedded"]
    db_emb.customers.insert_many(customers)
    db_emb.products.insert_many(products)
    db_emb.orders.insert_many(embedded_orders)

    print(f"Loaded {db_emb.orders.count_documents({}):,} orders into both databases!")

if __name__ == "__main__":
    main()
