'''Imports only the EMBEDDED model (customers, products, orders with OrderItems arrays).
scripts/load_data.py loads both models; use this when only the embedded database is needed.
Works from any folder: python dataset/import_embedded.py
'''
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from pymongo import MongoClient

# JSON files sit next to this script, so the import works from any working directory
DATASET_DIR = Path(__file__).resolve().parent


def load_json(filename):
    with open(DATASET_DIR / filename, "r", encoding="utf-8") as file:
        return json.load(file)


# Connect to MongoDB
client = MongoClient("mongodb://localhost:27017/")

# Select embedded database
db = client["ecommerce_embedded"]

customers = load_json("customers.json")
products = load_json("products.json")
orders = load_json("orders.json")
order_items = load_json("orderItems.json")

# Group order items by OrderID
items_by_order = defaultdict(list)

for item in order_items:
    order_id = item["OrderID"]

    # Keep the original order item fields,
    # but remove OrderID because it is no longer needed inside OrderItems
    embedded_item = {
        key: value
        for key, value in item.items()
        if key != "OrderID"
    }

    items_by_order[order_id].append(embedded_item)

# Add OrderItems array to each order; every order must have at least one item
for order in orders:
    if order["OrderID"] not in items_by_order:
        raise ValueError(f"Order {order['OrderID']} has no items")
    order["OrderItems"] = items_by_order[order["OrderID"]]
    # Store OrderDate as a BSON Date to match the ERD (DATE)
    order["OrderDate"] = datetime.fromisoformat(order["OrderDate"])

# Import into MongoDB (same collections as scripts/load_data.py)
db.customers.drop()
db.products.drop()
db.orders.drop()

db.customers.insert_many(customers)
db.products.insert_many(products)
db.orders.insert_many(orders)

print(f"Successfully imported {len(customers)} customers and {len(products)} products.")
print(f"Successfully imported {len(orders)} orders.")
print(f"Embedded {len(order_items)} order items.")

client.close()
