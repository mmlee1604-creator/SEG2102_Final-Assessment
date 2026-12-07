import pandas as pd
import matplotlib.pyplot as plt
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT_DIR / "results" / "benchmark_results.csv"
CHARTS_DIR = ROOT_DIR / "results"/ "charts"
CHARTS_DIR.mkdir(parents=True, exist_ok=True)

COLS = [
    "Dataset_Orders", "Experiment", "Model", "Storage_Total_MB",
    "avg_ms", "median_ms", "min_ms", "max_ms", "std_dev_ms"
]

# Read CSV safely whether or not the top header row is present
df = pd.read_csv(CSV_PATH)
if "Dataset_Orders" not in df.columns:
    df = pd.read_csv(CSV_PATH, header=None, names=COLS)

df["Dataset_Orders"] = df["Dataset_Orders"].astype(int)
df["avg_ms"] = df["avg_ms"].astype(float)
df["Storage_Total_MB"] = df["Storage_Total_MB"].astype(float)
df = df.sort_values(by=["Dataset_Orders", "Experiment", "Model"])

label_map = {
    "E1_Read_Single_Order": "E1: Single Order Read",
    "E2_Read_Customer_Orders": "E2: Customer Orders Read",
    "E3_Update_Item_Quantity": "E3: Item Qty Update",
    "E4_Insert_Order_With_Items": "E4: Order + Items Insert",
}
df["Exp_Label"] = df["Experiment"].map(label_map)

plt.rcParams.update({"font.size": 10, "axes.grid": True, "grid.alpha": 0.3})
colors = {"Embedded": "#1f77b4", "Referenced": "#d62728"}

# --- FIGURE 1: Grouped Bar Chart at 50,000 Orders ---
df_50k = df[df["Dataset_Orders"] == 50000]
pivot_50k = df_50k.pivot(index="Exp_Label", columns="Model", values="avg_ms")
ax = pivot_50k.plot(kind="bar", figsize=(8, 4.5), color=[colors["Embedded"], colors["Referenced"]], width=0.7)
ax.set_title("Average Execution Latency by Operation (50,000 Orders)")
ax.set_ylabel("Average Latency (ms)")
ax.set_xlabel("")
plt.xticks(rotation=15, ha="right")
for container in ax.containers:
    ax.bar_label(container, fmt="%.2f", padding=3, fontsize=8)
ax.margins(y=0.1)  # headroom so the tallest bar label stays inside the plot
plt.tight_layout()
plt.savefig(CHARTS_DIR / "fig1_latency_comparison_50k.png", dpi=300)
plt.close()

# --- FIGURE 2: Read Scalability (E1 & E2 across 1k, 10k, 50k) ---
fig, axes = plt.subplots(1, 2, figsize=(10, 4), sharey=True)
for idx, exp in enumerate(["E1_Read_Single_Order", "E2_Read_Customer_Orders"]):
    sub = df[df["Experiment"] == exp]
    for model in ["Embedded", "Referenced"]:
        m_sub = sub[sub["Model"] == model]
        axes[idx].plot(m_sub["Dataset_Orders"].astype(str), m_sub["avg_ms"],
                       marker="o", linewidth=2, label=model, color=colors[model])
    axes[idx].set_title(label_map[exp])
    axes[idx].set_xlabel("Dataset Size (Number of Orders)")
    if idx == 0:
        axes[idx].set_ylabel("Average Latency (ms)")
    axes[idx].legend()
plt.suptitle("Read Performance Scalability Across Dataset Sizes")
plt.tight_layout()
plt.savefig(CHARTS_DIR / "fig2_read_scalability.png", dpi=300)
plt.close()

# --- FIGURE 3: Update & Insert Scalability (E3 & E4 across 1k, 10k, 50k) ---
fig, axes = plt.subplots(1, 2, figsize=(10, 4), sharey=True)
for idx, exp in enumerate(["E3_Update_Item_Quantity", "E4_Insert_Order_With_Items"]):
    sub = df[df["Experiment"] == exp]
    for model in ["Embedded", "Referenced"]:
        m_sub = sub[sub["Model"] == model]
        axes[idx].plot(m_sub["Dataset_Orders"].astype(str), m_sub["avg_ms"],
                       marker="s", linewidth=2, label=model, color=colors[model])
    axes[idx].set_title(label_map[exp])
    axes[idx].set_xlabel("Dataset Size (Number of Orders)")
    if idx == 0:
        axes[idx].set_ylabel("Average Latency (ms)")
    axes[idx].legend()
plt.suptitle("Update & Write Scalability Across Dataset Sizes")
plt.tight_layout()
plt.savefig(CHARTS_DIR / "fig3_write_update_scalability.png", dpi=300)
plt.close()

# --- FIGURE 4: Storage Efficiency (MB across 1k, 10k, 50k) ---
storage_df = df.drop_duplicates(subset=["Dataset_Orders", "Model"])
pivot_storage = storage_df.pivot(index="Dataset_Orders", columns="Model", values="Storage_Total_MB")
ax = pivot_storage.plot(kind="bar", figsize=(7.5, 4.5), color=[colors["Embedded"], colors["Referenced"]], width=0.65)
ax.set_title("Total Database Storage Size (Data + Indexes)")
ax.set_ylabel("Storage Size (MB)")
ax.set_xlabel("Dataset Size (Number of Orders)")
plt.xticks(rotation=0)
for container in ax.containers:
    ax.bar_label(container, fmt="%.2f", padding=3, fontsize=8)
ax.margins(y=0.1)  # headroom so the tallest bar label stays inside the plot
plt.tight_layout()
plt.savefig(CHARTS_DIR / "fig4_storage_efficiency.png", dpi=300)
plt.close()

print(f"All 4 charts saved successfully to {CHARTS_DIR}")
