# Pharma Sales Data Wrangling

## Objective
Transform multi-source pharmaceutical sales data into validated, business-ready revenue insights using Python and PostgreSQL.

## Technologies Used
- Python
- Pandas and NumPy
- PostgreSQL
- SQLAlchemy
- ConfigParser
- Logging

## Project Workflow
1. Read configuration and initialize logging.
2. Establish database connection and initialize tables.
3. Standardize data, remove duplicates and quarantine invalid orders.
4. Merge datasets and apply commercial business rules.
5. Generate territory-wise performance summaries.
6. Load processed data into PostgreSQL.

## Business Rules
- Apply field sales overrides.
- Exclude cancelled orders.
- Cap rebates at 25%.
- Apply cold-chain surcharges.
- Classify orders into Platinum, Gold and Standard revenue tiers.

## Execution

Install dependencies:

`pip install -r requirements.txt`

Configure database credentials in `config/settings.ini` and run:

`python src/wrangle_pharma_sales.py`

## Results

| Output | Records |
|---|---:|
| Raw ERP orders | 9 |
| Unique orders | 8 |
| Quarantined orders | 3 |
| Final billable orders | 4 |
| Territory summaries | 3 |

**Total net revenue:** 27,105.00

## Logging and Error Handling
The script maintains a single timestamp-named log file in append mode, recording execution steps, record counts, start and end times, and errors.

## Idempotency
Repeated executions refresh the destination tables without accumulating duplicate records.

## Author
Sadia — Batch 16, Python Task 3