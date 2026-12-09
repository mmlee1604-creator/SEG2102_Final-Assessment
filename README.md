# SEG2102 Final Assessment: Embedded vs Referenced Data Models in MongoDB

This project compares two MongoDB document models for the same e-commerce schema (Customer, Product, Orders, OrderItem):

- **Embedded**: each order document holds its items in an `OrderItems` array.
- **Referenced**: order items live in a separate `orderItems` collection and are joined to orders with `$lookup`.

Both models are loaded from the same synthetic dataset and benchmarked on read, update and insert operations at 1,000, 10,000 and 50,000 orders.

## Repository layout

```
ERD diagram.svg            Entity-relationship diagram of the source schema
dataset/                   Generated source data (50,000-order version)
  customers.json, products.json, orders.json, orderItems.json
  check_references.py      Referential integrity checks on both databases
  import_embedded.py       Loads only the embedded model
database/                  Exports of the two MongoDB databases (mongoexport --jsonArray format)
  ecommerce_embedded/      customers, products, orders (with embedded OrderItems)
  ecommerce_referenced/    customers, products, orders, orderItems
scripts/
  generate_dataset.py      Generates the synthetic dataset into dataset/
  load_data.py             Drops and reloads both databases from dataset/
  benchmark.py             Runs experiments E1-E4 and writes results/benchmark_results.csv
  plot_results.py          Draws the charts in results/charts/
  export_data.py           Exports both databases to database/
results/
  benchmark_results.csv    Latency statistics and storage size per dataset size, experiment and model
  charts/                  Figures 1-4
References/                Journal articles cited in the report
```

## Data model

| Entity    | Key         | Fields                                          |
|-----------|-------------|-------------------------------------------------|
| Customer  | `CustomerID` (e.g. `C00001`) | Name, Email, ContactNo, Address |
| Product   | `ProductID` (e.g. `P0001`)   | ProductName, Category, Price    |
| Orders    | `OrderID` (e.g. `O00001`)    | CustomerID, OrderDate, Status   |
| OrderItem | `OrderItemID` (e.g. `I000001`) | OrderID, ProductID, Quantity, Subtotal |

Each order has 1 to 8 items, with no repeated product in one order. `Subtotal` equals `Product.Price × Quantity`. `OrderDate` is stored as a BSON Date. In the embedded model the items drop the `OrderID` field because the parent order implies it.

## Requirements

- Python 3 (developed on 3.14)
- MongoDB running locally at `mongodb://localhost:27017/`
- Python packages:

```
pip install pymongo pandas matplotlib
```

## Running the pipeline

Run every script from the project root.

```
python scripts/generate_dataset.py   # 1. write dataset/*.json
python scripts/load_data.py          # 2. load ecommerce_embedded and ecommerce_referenced
python dataset/check_references.py   # 3. optional: check references and that every order has items
python scripts/benchmark.py          # 4. run E1-E4, update results/benchmark_results.csv
python scripts/plot_results.py       # 5. redraw results/charts/
python scripts/export_data.py        # 6. optional: export both databases to database/
```

`load_data.py` drops both databases before loading. Wait for it to finish before starting another load, otherwise documents can be inserted twice. At 50,000 orders, both databases should hold 50,000 orders, and the referenced database should hold 200,000 order items.

### Running other dataset sizes

`generate_dataset.py` has no size argument. It defaults to 50,000 customers, 50,000 orders, 200,000 items and 1,000 products. To generate a different size `N` without editing the file:

```
python -c "import sys; sys.path.insert(0,'scripts'); import generate_dataset as g; g.N_CUSTOMERS=N; g.N_ORDERS=N; g.N_ITEMS=4*N; g.main()"
```

Then run `load_data.py` and `benchmark.py` for that size. `benchmark.py` replaces the CSV rows for the current size and keeps rows for other sizes. Generation overwrites `dataset/`, so finish a multi-size run by regenerating and reloading the 50,000-order dataset. The random seed (2102) reproduces identical data for the same size.

## Experiments

Each operation runs 5 warm-up times and 30 measured times. `benchmark.py` records the average, median, minimum, maximum and standard deviation in milliseconds, plus total storage (data and indexes) from `dbStats`. Both databases get matching indexes on `OrderID` and `CustomerID`, and the referenced `orderItems` collection also gets indexes on `OrderID` and `ProductID`.

| ID | Operation | Embedded | Referenced |
|----|-----------|----------|------------|
| E1 | Read order `O00500` with its items | `find_one` | `$match` + `$lookup` |
| E2 | Read all orders of the customer with the most orders | `find` | `$match` + `$lookup` |
| E3 | Update one item's Quantity and Subtotal in `O00500` | positional `$set` on the array | `update_one` on `orderItems` |
| E4 | Insert a new order with 3 items | one `insert_one` | `insert_one` + `insert_many` |

E3 cycles the quantity through 1 to 10 so every run changes the stored value. After the run, `benchmark.py` restores the E3 item and deletes the test order `O99999`, so the databases end in their loaded state.

## Results (50,000 orders)

Average latency in ms, from `results/benchmark_results.csv`:

| Experiment | Embedded | Referenced |
|------------|---------:|-----------:|
| E1 single order read    | 0.94 | 2.92 |
| E2 customer orders read | 1.14 | 3.27 |
| E3 item quantity update | 1.48 | 1.34 |
| E4 order + items insert | 0.79 | 1.50 |
| Total storage (MB)      | 33.48 | 44.89 |

The embedded model was faster for reads and inserts and used less storage. Update times for the two models were roughly equal. Absolute latencies vary between sessions, so compare numbers only within one benchmark run.

Charts:

- `results/charts/fig1_latency_comparison_50k.png`: latency per operation at 50,000 orders
- `results/charts/fig2_read_scalability.png`: E1 and E2 across dataset sizes
- `results/charts/fig3_write_update_scalability.png`: E3 and E4 across dataset sizes
- `results/charts/fig4_storage_efficiency.png`: storage size across dataset sizes
