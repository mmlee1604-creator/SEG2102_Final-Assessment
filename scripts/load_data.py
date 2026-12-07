'''Drops previous records and reloads new datasets in both embedded and referenced models to test different dataset sizes (scalability)

Run from the project root: python scripts/load_data.py
'''
import json
from datetime import datetime
from pathlib import Path
from pymongo import MongoClient

MONGO_URI = "mongodb://localhost:27017/"
ROOT_DIR = Path(__file__).resolve().parent.parent
DATASET_DIR = ROOT_DIR / "dataset"

def load_json(filename):
    with open(DATASET_DIR / filename, "r", encoding="utf-8") as f:
        return json.load(f)

def copies(docs):
    """insert_many adds an _id to every dict it is given, so each database gets its own copies."""
    return [dict(d) for d in docs]

def main():
    client = MongoClient(MONGO_URI)

    # Load generated JSON files from dataset
    customers = load_json("customers.json")
    products = load_json("products.json")
    orders = load_json("orders.json")
    order_items = load_json("orderItems.json")

    # JSON has no date type; store OrderDate as a BSON Date to match the ERD (DATE)
    for order in orders:
        order["OrderDate"] = datetime.fromisoformat(order["OrderDate"])

    # Every order must have at least one item (Orders 1 : 1..N OrderItem)
    item_order_ids = {item["OrderID"] for item in order_items}
    missing = [o["OrderID"] for o in orders if o["OrderID"] not in item_order_ids]
    if missing:
        raise ValueError(f"{len(missing)} orders have no items, e.g. {missing[:5]}")

    # Reset and populate REFERENCED database
    client.drop_database("ecommerce_referenced")
    db_ref = client["ecommerce_referenced"]
    db_ref.customers.insert_many(copies(customers))
    db_ref.products.insert_many(copies(products))
    db_ref.orders.insert_many(copies(orders))
    db_ref.orderItems.insert_many(copies(order_items))

    # Group orderItems by OrderID for the EMBEDDED database (OrderID is implied by the parent order)
    items_by_order = {}
    for item in order_items:
        item_copy = {k: v for k, v in item.items() if k != "OrderID"}
        items_by_order.setdefault(item["OrderID"], []).append(item_copy)

    embedded_orders = []
    for order in orders:
        order_doc = dict(order)
        order_doc["OrderItems"] = items_by_order[order["OrderID"]]
        embedded_orders.append(order_doc)

    # Reset and populate EMBEDDED database
    client.drop_database("ecommerce_embedded")
    db_emb = client["ecommerce_embedded"]
    db_emb.customers.insert_many(copies(customers))
    db_emb.products.insert_many(copies(products))
    db_emb.orders.insert_many(embedded_orders)

    print(f"Loaded {db_emb.orders.count_documents({}):,} orders into both databases!")

if __name__ == "__main__":
    main()
