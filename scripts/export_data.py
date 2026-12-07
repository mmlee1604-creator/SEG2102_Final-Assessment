'''Exports every collection of the embedded and referenced databases to database/<db>/<collection>.json
Output matches the mongoexport --jsonArray format (ObjectId written as {"$oid": ...}).
Run from the project root: python scripts/export_data.py
'''
from pathlib import Path
from bson import json_util
from pymongo import MongoClient

MONGO_URI = "mongodb://localhost:27017/"
DATABASES = ["ecommerce_embedded", "ecommerce_referenced"]
ROOT_DIR = Path(__file__).resolve().parent.parent
EXPORT_DIR = ROOT_DIR / "database"
JSON_OPTIONS = json_util.JSONOptions(json_mode=json_util.JSONMode.RELAXED)


def main():
    client = MongoClient(MONGO_URI)
    for db_name in DATABASES:
        db = client[db_name]
        out_dir = EXPORT_DIR / db_name
        out_dir.mkdir(parents=True, exist_ok=True)
        for col_name in sorted(db.list_collection_names()):
            docs = list(db[col_name].find().sort("_id", 1))
            with open(out_dir / f"{col_name}.json", "w", encoding="utf-8") as f:
                f.write(json_util.dumps(docs, indent=2, ensure_ascii=False, json_options=JSON_OPTIONS))
                f.write("\n")
            print(f"{db_name}.{col_name}: {len(docs):,} documents")


if __name__ == "__main__":
    main()
