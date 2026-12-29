# WA-SRank: Workload-Aware Schema Ranking for MongoDB Document Stores

This repository re-implements the SRank schema-ranking method (Sachdeva et al., DKE 2024), proposes a workload-aware extension (WA-SRank), and evaluates both against measured MongoDB performance on an e-commerce schema (Customer, Product, Orders, OrderItem).

## Problem statement

A document database such as MongoDB lets the same data be stored with different amounts of embedding, and the choice changes read latency, write cost and storage. SRank ranks candidate schemas before deployment, but its score depends only on path coverage, the share of a query's entity pairs that a schema embeds. It therefore rewards embedding for reads and writes alike, gives every query the same weight regardless of how often it runs, and ignores the cost of updating data that is copied into many documents. As a result, SRank recommends the same schema for a read-heavy and a write-heavy workload, even though those workloads favour different designs.

This project asks whether adding three workload-aware components to SRank (query frequency weighting F, access-root awareness A and a redundancy penalty R) makes the predicted ranking agree better with the measured ranking. The measured ranking comes from running five MongoDB schemas (S1-S5) under read-heavy, balanced and write-heavy workloads, at two dataset sizes and three client counts. An ablation study removes each component to measure its contribution.

The work has two parts:

1. **Preliminary experiment:** embedded vs referenced models (E1-E4 at 1,000, 10,000 and 50,000 orders), which shows how the data model affects each operation type.
   - **Embedded**: each order document holds its items in an `OrderItems` array.
   - **Referenced**: order items live in a separate `orderItems` collection and are joined to orders with `$lookup`.
2. **Main study:** SRank baseline reproduction, the WA-SRank extension and the mixed-workload benchmark (see [Baseline (SRank) and proposed extension (WA-SRank)](#baseline-srank-and-proposed-extension-wa-srank)).

## Repository layout

```
figures/
  ERD diagram.png          Entity-relationship diagram of the source schema
  fig_methodology_flow.png Methodology flow diagram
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
  srank_model.py           SRank and WA-SRank scoring (re-implementation of the base paper)
  srank_reproduce_hrs.py   Reproduces the paper's HRS case (Tables 3-6)
  srank_ecommerce.py       SRank, WA-SRank and ablation predictions for schemas S1-S5
  load_schemas.py          Loads schemas S1-S5 into srank_s1 ... srank_s5
  workload_benchmark.py    Correctness checks and mixed-workload benchmark on S1-S5
  evaluate_ranking.py      Compares predicted and measured rankings, draws Figures 5-9
  extra_analysis.py        Baselines, paired tests, noise (CV) and ablation summary for Section IV
results/
  benchmark_results.csv    Latency statistics and storage size per dataset size, experiment and model
  charts/                  Figures 1-4
  srank/                   SRank reproduction, predictions, ranking evaluation and ablation summary
  workload/                Workload benchmark runs, per-query latencies, storage, verification, Figures 5-9
screenshots/               Execution evidence from the final benchmark run (see Execution Evidence)
References/                Journal articles cited in the report
LICENSE                    MIT License for the code, data and results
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
pip install pymongo pandas matplotlib scipy
```

### Test environment

All committed results and screenshots were produced on this machine:

| Item | Value |
|------|-------|
| Machine | Dell XPS 13 9345 (laptop) |
| CPU | Qualcomm Snapdragon X Elite X1E80100, 12 cores / 12 threads (ARM64) |
| RAM | 32 GB (31.6 GB usable) |
| Storage | Samsung PM9C1a 1 TB NVMe SSD |
| OS | Windows 11 Home, version 10.0.26300 (ARM64) |
| DBMS | MongoDB Community Server 9.0.8, WiredTiger storage engine, default configuration (cache 15.3 GB) |
| Topology | Single standalone `mongod` on the same machine as the client (no replica set, no sharding, authentication off) |
| Language | Python 3.14.0 |
| Libraries | pymongo 4.20.1, pandas 3.0.2, numpy 2.4.4, scipy 1.17.1, matplotlib 3.10.9 |

The client and the database share the laptop, and background processes (OneDrive sync, the IDE) were running. The workload benchmark design accounts for this (see below), but absolute latencies are specific to this machine.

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
| E1 single order read    | 0.67 | 3.26 |
| E2 customer orders read | 1.36 | 3.56 |
| E3 item quantity update | 1.59 | 1.17 |
| E4 order + items insert | 0.56 | 1.22 |
| Total storage (MB)      | 33.48 | 44.89 |

The embedded model was faster for reads and inserts and used less storage. For E3, the referenced model was slightly faster at all three dataset sizes (0.25–0.48 ms), likely because it updates a small `orderItems` document instead of an element inside the order's array. The absolute difference is small. Absolute latencies vary between sessions, so compare numbers only within one benchmark run.

Charts:

- `results/charts/fig1_latency_comparison_50k.png`: latency per operation at 50,000 orders
- `results/charts/fig2_read_scalability.png`: E1 and E2 across dataset sizes
- `results/charts/fig3_write_update_scalability.png`: E3 and E4 across dataset sizes
- `results/charts/fig4_storage_efficiency.png`: storage size across dataset sizes

## Baseline (SRank) and proposed extension (WA-SRank)

**Base paper.** S. Sachdeva, N. Bansal and H. Bansal, "SRank: Guiding schema selection in NoSQL document stores," *Data & Knowledge Engineering*, vol. 154, art. 102360, 2024, doi:[10.1016/j.datak.2024.102360](https://doi.org/10.1016/j.datak.2024.102360). The paper does not publish code or data, so SRank is re-implemented from its Section 3 (`scripts/srank_model.py`). No third-party code is reused.

**SRank** scores each candidate schema as the mean over workload queries of path coverage (PC, the share of a query's entity pairs that the schema embeds) plus a query metric (QM). QM depends only on the query, so the ranking is decided by PC alone, which rewards embedding for both reads and writes and ignores how often each query runs.

**WA-SRank** (proposed) keeps PC and adds three components, each of which can be switched off for the ablation study:

| Component | What it changes |
|-----------|-----------------|
| F: frequency weighting | Weights each query by its share of the workload mix instead of the unweighted mean |
| A: access-root awareness | A read pays `depth/L` when its starting entity is nested; a write keeps the PC benefit only when its target is a top-level document, otherwise it pays `depth/L` |
| R: redundancy penalty | A write to an entity stored as several copies pays `rho * log10(copies) / log10(n_max)` (the paper calls this weight λ, so it is not confused with Spearman's ρ) |

With F, A and R all switched off, WA-SRank ranks schemas exactly like SRank.

**Schema alternatives** for the e-commerce ERD, each loaded into its own database (`srank_s1` ... `srank_s5`):

| Schema | Structure |
|--------|-----------|
| S1 | Full referencing: customers, products, orders, orderItems |
| S2 | Items embedded in orders (same structure as `ecommerce_embedded`) |
| S3 | Items and a product snapshot (name, category, price) embedded in orders; products kept as the catalogue |
| S4 | Orders and items embedded in customers |
| S5 | Orders, items and product snapshot embedded in customers |

**Workload queries:** Q1 read an order with items, Q2 read a customer with all orders and items, Q3 read an order with items and product details, Q4 update an item's quantity and subtotal, Q5 insert an order with 3 items, Q6 rename a product (propagated to the snapshots in S3 and S5). Mixes: read-heavy (90 % reads), balanced (50 %), write-heavy (10 %); see `WORKLOADS` in `scripts/srank_ecommerce.py`.

### Running the SRank pipeline

```
python scripts/srank_reproduce_hrs.py              # 1. reproduce the paper's HRS case (Tables 3-6)
python scripts/srank_ecommerce.py                  # 2. SRank, WA-SRank and ablation predictions
python scripts/load_schemas.py --orders 10000      # 3. load S1-S5 at 10,000 orders
python scripts/workload_benchmark.py               # 4. correctness checks, then mixed-workload benchmark
python scripts/load_schemas.py --orders 50000      # 5. repeat steps 3-4 for 50,000 orders
python scripts/workload_benchmark.py
python scripts/evaluate_ranking.py                 # 6. predicted vs measured rankings, charts
python scripts/extra_analysis.py                  # 7. baselines, paired tests, noise, ablation summary
```

`load_schemas.py` generates the data in memory with the same generator and seed as `generate_dataset.py`, so it does not touch `dataset/` or the two databases used by `benchmark.py`. Wait for each load to finish before starting the benchmark.

`workload_benchmark.py` first checks that Q1-Q3 return identical results in all five schemas for 25 random targets, that each write is visible in every schema, and that a product rename leaves no stale copies in S3 and S5 (`results/workload/verification_<size>.txt`). It stops if any check fails. The benchmark is closed-loop: 1, 4 or 8 client threads pick queries at random according to the mix (seeded) and record each latency. Every schema gets 8 s of measurement per repetition, split into 4 slices of 2 s (each after 0.5 s of unrecorded warm-up). The five schemas take turns slice by slice, with the order rotated per slice and per repetition, so background load on the machine is spread evenly over the schemas instead of hitting one schema's run. After each slice the script deletes the inserted orders and restores every updated item and product; after each round of slices it runs `fsync` and waits 0.5 s. There are 3 repetitions per configuration.

Two earlier designs were discarded. Running each schema for 8 s in one block let dirty pages left by write-heavy runs slow down the next runs (one configuration dropped from about 1,500 to 135 ops/s). Adding `fsync` between blocks fixed that, but background processes on the test laptop (OneDrive sync, the IDE) still changed throughput by up to 40 % between blocks, which was larger than some differences between schemas. Interleaving the schemas addresses this. Options: `--clients`, `--reps`, `--duration`, `--warmup`, `--workloads`, `--verify-only`.

### Outputs

| File | Content |
|------|---------|
| `results/srank/hrs_reproduction.md`, `.csv` | Our SRank values vs the paper's Tables 3-6, and a rank-correlation check of the paper's own validation (Table 15) |
| `results/srank/predictions.md`, `.csv` | PC, QM, and the rank each method gives each schema per workload and size |
| `results/workload/workload_runs.csv` | One row per run: throughput, mean, p50, p95, p99 latency, errors, mongod resident memory |
| `results/workload/workload_queries.csv` | Per-query count, mean and p95 latency for each run |
| `results/workload/storage.csv` | Data and index size per schema |
| `results/srank/evaluation.md` | Kendall tau, Spearman rho, top-1 hit and regret per method, measured means ± SD |
| `results/srank/ranking_evaluation.csv` | The same metrics per ground truth, dataset size, workload, client count and method |
| `results/srank/ablation_summary.csv` | The same metrics averaged per method (ablation table) |
| `results/srank/extra_analysis.txt` | Output of `extra_analysis.py`: per-workload results, static-policy and random baselines, Wilcoxon tests and bootstrap 95 % intervals over the 18 configurations, ablation changes, throughput mean/SD/CV, and embedded-vs-referenced ratios. It is the source of Tables V, VII and X-XII in the report |
| `results/workload/charts/` | Figures 5-9: throughput, p95, client scalability, ranking accuracy, storage |

## Execution Evidence

Screenshots of the final benchmark run are in `screenshots/`. The latency and storage values in screenshots 01, 02 and 05 are the same values stored in `results/benchmark_results.csv` and reported above.

| Screenshot | What it shows |
|------------|---------------|
| `01_run_1k.png` | Generate, load and benchmark the 1,000-order dataset |
| `02_run_10k.png` | Generate, load and benchmark the 10,000-order dataset |
| `03_prepare_50k.png` | Regenerate the 50,000-order dataset (`git status` shows `dataset/` is unchanged) and load it |
| `04_check_references.png` | Referential integrity checks on the 50,000-order databases, all PASS |
| `05_run_50k.png` | Benchmark the 50,000-order dataset, redraw the charts and export both databases |
| `06_embedded_order.png` | Order `O00500` in MongoDB Compass with its embedded `OrderItems` array |
| `07_referenced_lookup.png` | The same order in the referenced model, joined to `orderItems` with `$match` + `$lookup` |
| `08_embedded_collections.png` | Collections, document counts and indexes in `ecommerce_embedded` |
| `09_referenced_collections.png` | Collections, document counts and indexes in `ecommerce_referenced` |
| `10_srank_hrs_reproduction.png` | `srank_reproduce_hrs.py`: SRank re-implementation vs the paper's HRS case (Tables 4 and 5 fully match, Tables 3 and 6 47/49 cells) |
| `11_srank_predictions.png` | `srank_ecommerce.py`: schema recommended by SRank and WA-SRank for each workload at 10,000 and 50,000 orders |
| `12_workload_verification_50k.png` | `workload_benchmark.py --verify-only`: correctness and integrity checks on S1-S5 at 50,000 orders, all PASS |
| `13_ranking_evaluation.png` | `evaluate_ranking.py`: ablation summary (Kendall tau, Spearman rho, top-1 hit, regret) computed from `results/workload/workload_runs.csv` |

Screenshots 06 to 09 were taken after the final 50,000-order load, with the same indexes that `benchmark.py` creates. Compass shows sizes in decimal MB, while `benchmark.py` reports `Storage_Total_MB` as (data + index bytes) / 1024², so the two only roughly agree. The storage figures in this README and the report come from the CSV.

Screenshots 10 to 13 rerun the SRank pipeline on the committed results. The scripts are deterministic, so they rewrote their output files with identical content; only the timestamp in `results/workload/verification_50000.txt` changed.

## License

The source code, generated datasets and results in this repository are released under the MIT License (see `LICENSE`). The SRank method belongs to its original authors (Sachdeva et al., doi:[10.1016/j.datak.2024.102360](https://doi.org/10.1016/j.datak.2024.102360)); this repository contains an independent re-implementation and no code from the paper, because none was published. The articles in `References/` remain the property of their publishers and authors and are not covered by the MIT License.
