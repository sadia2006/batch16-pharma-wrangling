
####################################################################
# Script Name   : wrangle_pharma_sales.py
# Objective     : Transform multi-source pharma sales data into
#                 validated, business-ready revenue insights.
# Created By    : Sadia
# Created Date  : 17-12-2026
# Modified By   :
# Modified Date :
# Comments      : Batch 16 - Python Task 3
####################################################################

# PSEUDOCODE
# 1. Load configuration and initialize logging.
# 2. Establish database connection and initialize tables.
# 3. Standardize, deduplicate and quarantine invalid orders.
# 4. Merge datasets and apply commercial business rules.
# 5. Generate territory-wise performance summary.
# 6. Load results into PostgreSQL and log execution status.

import sys
import logging
import configparser
import pandas as pd
import numpy as np
from pathlib import Path
from datetime import datetime
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL


# ------------------------------------------------------------------
# SECTION 1: Configuration and Logging
# ------------------------------------------------------------------

BASE = Path(__file__).resolve().parent.parent
SCRIPT = Path(__file__).name

log_dir = BASE / "logs"
log_dir.mkdir(exist_ok=True)

timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

log_file = next(
    iter(sorted(log_dir.glob("wrangle_pharma_sales_*.log"))),
    log_dir / f"wrangle_pharma_sales_{timestamp}.log"
)

logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    handlers=[
        logging.FileHandler(log_file, mode="a"),
        logging.StreamHandler(sys.stdout)
    ]
)


def current_time():
    return datetime.now().strftime("%d/%m/%Y %H:%M:%S")


def load_config():
    config = configparser.ConfigParser(interpolation=None)

    if not config.read(BASE / "config/settings.ini"):
        raise FileNotFoundError("Configuration file not found")

    return config["database"], config["business_rules"], config["paths"]




# ------------------------------------------------------------------
# SECTION 2: Database Connection and Schema Initialization
# ------------------------------------------------------------------

def initialize_db():
    engine = create_engine(URL.create(
        "postgresql+psycopg2",
        username=db["user"],
        password=db["password"],
        host=db["host"],
        port=db.getint("port"),
        database=db["dbname"]
    ))

    with engine.begin() as conn:
        conn.execute(text((BASE / paths["sql_init_file"]).read_text()))

  
    return engine


# ------------------------------------------------------------------
# SECTION 3: Data Standardization and Quarantine
# ------------------------------------------------------------------

def read_clean(filename):
    df = pd.read_csv(BASE / paths["incoming_dir"] / filename)

    for col in df.select_dtypes(include=["object", "string"]).columns:
        df[col] = df[col].str.strip().replace("", np.nan)

    for col in ["order_id", "hcp_id", "hcp_name", "drug_code",
                "territory", "erp_status", "override_status"]:
        if col in df.columns:
            df[col] = df[col].str.upper()

    return df


def quarantine_orders(orders, master):
    orders = orders.drop_duplicates("order_id", keep="last").copy()
    orders["vials_qty"] = pd.to_numeric(
        orders["vials_qty"], errors="coerce"
    )

    orders["rejection_reason"] = np.select(
        [
            orders["hcp_id"].isna(),
            orders["vials_qty"].isna() | (orders["vials_qty"] <= 0),
            ~orders["drug_code"].isin(master["drug_code"])
        ],
        [
            "Missing mandatory HCP ID",
            "Invalid non-positive vial quantity",
            "Unknown or missing drug code"
        ],
        default=""
    )

    invalid = orders["rejection_reason"] != ""

    rejected = orders.loc[invalid, [
        "order_id", "hcp_id", "drug_code",
        "vials_qty", "rejection_reason"
    ]].rename(columns={
        col: f"raw_{col}" for col in
        ["order_id", "hcp_id", "drug_code", "vials_qty"]
    })

    logging.info("Unique orders: %d", len(orders))
    logging.info("Quarantined orders: %d", len(rejected))
    logging.info("Valid orders: %d", (~invalid).sum())

    return orders.loc[~invalid].drop(columns="rejection_reason"), rejected


# ------------------------------------------------------------------
# SECTION 4: Merging and Business Rule Transformations
# ------------------------------------------------------------------

def transform_orders(orders, master, adjustments):
    df = orders.merge(master, on="drug_code", how="left")
    df = df.merge(
        adjustments.drop_duplicates("order_id", keep="last"),
        on="order_id", how="left"
    )

    df["order_status"] = df["override_status"].combine_first(df["erp_status"])
    df = df[df["order_status"] != "CANCELLED"].copy()

    df["order_date"] = pd.to_datetime(
        df["order_date"], format="mixed", dayfirst=True
    ).dt.date

    df["applied_rebate_pct"] = (
        df["override_rebate_pct"].combine_first(df["erp_rebate_pct"])
        .fillna(0).clip(upper=rules.getfloat("max_allowed_rebate_pct"))
    )

    df["gross_amount"] = (df["vials_qty"] * df["wac_unit_price"]).round(2)

    df["rebate_amount"] = (
        df["gross_amount"] * df["applied_rebate_pct"] / 100
    ).round(2)

    df["cold_chain_fee"] = np.where(
        df["requires_cold_chain"],
        df["vials_qty"] * rules.getfloat("cold_chain_surcharge_per_vial"),
        0
    ).round(2)

    df["final_net_revenue"] = (
        df["gross_amount"] - df["rebate_amount"] + df["cold_chain_fee"]
    ).round(2)

    df["revenue_tier"] = np.select(
        [
            df["final_net_revenue"] >= rules.getfloat("platinum_order_threshold"),
            df["final_net_revenue"] >= rules.getfloat("gold_order_threshold")
        ],
        ["PLATINUM", "GOLD"],
        default="STANDARD"
    )

    logging.info("Billable orders after transformations: %d", len(df))

    return df.drop(columns=[
        "erp_status", "erp_rebate_pct", "override_status",
        "override_rebate_pct", "sales_rep_notes"
    ])


# ------------------------------------------------------------------
# SECTION 5: Territory Aggregation
# ------------------------------------------------------------------

def territory_summary(df):
    summary = df.assign(
        cold_chain_vials=np.where(
            df["requires_cold_chain"], df["vials_qty"], 0
        )
    ).groupby("territory", as_index=False).agg(
        total_valid_orders=("order_id", "count"),
        delivered_orders=("order_status", lambda s: (s == "DELIVERED").sum()),
        total_vials_sold=("vials_qty", "sum"),
        cold_chain_vials=("cold_chain_vials", "sum"),
        total_net_revenue=("final_net_revenue", "sum"),
        avg_order_revenue=("final_net_revenue", "mean")
    ).round(2)

    logging.info("Territory summaries generated: %d", len(summary))
    return summary


# ------------------------------------------------------------------
# SECTION 6: Database Persistence and Main Execution
# ------------------------------------------------------------------

def load_data(engine, sales, rejected, summary):
    tables = {
        "wrangled_specialty_sales": sales,
        "quarantine_rejected_orders": rejected,
        "territory_performance_summary": summary
    }

    with engine.begin() as conn:
        for table, df in tables.items():
            conn.execute(text(f"TRUNCATE TABLE {table} RESTART IDENTITY"))
            df.to_sql(table, conn, if_exists="append", index=False)

    for table, df in tables.items():
        logging.info("%s: %d records loaded", table, len(df))


def main():
    global db, rules, paths

    logging.info("\n%s started at %s\n", SCRIPT, current_time())

    step = 1

    try:
        logging.info("step_1: Reading configuration file.")
        db, rules, paths = load_config()

        step = 2
        logging.info("\nstep_2: Connecting to PostgreSQL and initializing tables.")
        engine = initialize_db()

        step = 3
        logging.info("\nstep_3: Standardizing data and quarantining invalid orders.")

        orders = read_clean("erp_pharmacy_orders.csv")
        master = read_clean("drug_pricing_master.csv")
        adjustments = read_clean("field_sales_adjustments.csv")

        logging.info("Raw ERP orders: %d", len(orders))
        valid, rejected = quarantine_orders(orders, master)

        step = 4
        logging.info("\nstep_4: Merging datasets and applying business rules.")
        sales = transform_orders(valid, master, adjustments)

        step = 5
        logging.info("\nstep_5: Generating territory performance summary.")
        summary = territory_summary(sales)

        step = 6
        logging.info("\nstep_6: Loading data into PostgreSQL.")
        load_data(engine, sales, rejected, summary)

        logging.info("\n%s completed at %s\n", SCRIPT, current_time())
        return 0

    except Exception as e:
        logging.error("ERROR: step_%d failed - %s", step, e)
        logging.info("\n%s failed at %s\n", SCRIPT, current_time())
        return 1


if __name__ == "__main__":
    sys.exit(main())