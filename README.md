# IMS — Inventory Management System

Internal company **Inventory Management System (IMS)** built with **Flask**, **PostgreSQL**, and **Vanilla ES6 / CSS** (RTL Persian/English UI with no Node.js build pipeline), featuring a hybrid 21-table specification architecture, immutable Jalali transaction ledger, Excel import/BOM/export engines, 4-role RBAC, and multi-instance Docker deployment.

---

## Key Capabilities

- **9 Built-in Component Types (`1:1` Strict PostgreSQL Tables)**:
  - **Electronic Items (`electronic_item`)**: Model, package size, mounting type (`SMD`/`DIP`), voltage, material.
  - **Screws (`screw`)**: Diameter & length (`mm`), material (`STAINLESS_STEEL`/`BLACK`/`WHITE`), head type (`سرخزینه`, `آلنی`, `قارچی`, `مغزی`, `شش ضلعی`), drive type (`چهارسو`, `آلنی`).
  - **Nuts (`nut`)**: Diameter (`mm`), material (`STAINLESS_STEEL`/`IRON`/`PLASTIC`).
  - **Spacers (`spacer`)**: Diameter & length (`mm`), material (`STAINLESS_STEEL`/`PLASTIC`), type (`F`/`H`).
  - **Washers (`washer`)**: Inner diameter & outer diameter (`mm`, with `outer_diameter > inner_diameter`), type (`PLAIN`/`SPRING`), material (`STAINLESS_STEEL`/`IRON`/`PLASTIC`/`PAPER`).
  - **O-Rings (`o_ring`)**: Inner diameter & outer diameter (`mm`), PostgreSQL-computed `cross_section`, material (`NBR`/`VITON`/`SILICONE`).
  - **Angle Bars / نبشی (`angle_bar`)**: Length & width (`mm`), material (`ALUMINUM`/`IRON`/`PLASTIC`).
  - **Custom Fabricated Parts (`custom_part`)**: Name, material, and `.pdf` / `.step` / `.stp` CAD drawing attachments.
  - **Assembled Items (`assembled_item`)**: Multi-level BOM component recipes (`assembled_item_component` with cycle-prevention triggers) and serialized finished-unit tracking (`assembled_item_unit`).
- **Hybrid Dynamic Specification Engine (`/spec-templates`)**:
  - Administrators (`admin`) can define new part categories at runtime (e.g., ball bearings, connectors, relays) stored in `spec_template` + `dynamic_item_spec` (`JSONB` + GIN index) without schema migrations or redeployment.
  - Supports `text`, `number` (with units such as `mm`), and `enum` dropdown fields, cross-field numeric `validation_rules` (`gt` / `gte`), automatic category provisioning, dynamic inventory filtering, Excel templates, and multi-sheet exports.
- **Immutable Ledger, Valuation & Jalali Historical Snapshots**:
  - Trigger-enforced immutable `inventory_transaction` ledger (`OPENING`, `PURCHASE_IN`, `ADJUSTMENT_IN`, `ASSEMBLY_IN`, `OUT`, `ADJUSTMENT_OUT`, `SCRAP_OUT`, `ASSEMBLY_OUT`) with concurrency row locking (`SELECT ... FOR UPDATE`), `قیمت میانگین` (weighted average cost), last purchase cost (`LPC`), Rial/Toman display, and point-in-time `as_of_date` historical reports (`wac_after`, `lpc_after`, `stock_after`).
  - All timestamps and report filenames use Tehran Jalali dates (`created_at_jalali`).
- **4-Role RBAC & Security Hardening**:
  - **`admin` (`مدیر سیستم`)**: Full system control including user & role management (`/users`), audit logs (`/api/audit-logs`), and dynamic spec templates (`/spec-templates`).
  - **`warehouse_manager` (`مدیر انبار`) & `accountant` (`حسابدار`)**: Full inventory, category management (`PUT`/`DELETE`), Excel initial import (`/excel`), all-user transaction visibility, and all Excel exports (`/api/export/*`, `/api/bom/export`, `/api/items/assembly-bom-template`).
  - **`employee` (`کارمند`)**: Full inventory & transaction creation plus BOM calculation, scoped strictly to **own transactions only** across transactions/dashboard/analytics/item-history views, with Excel exports/imports and user management blocked (`403`).
  - Protected with `scrypt`/`pbkdf2` password hashes, login rate limiting, `token_version` session revocation, CSRF (`Origin`/`Referer` + `X-CSRF-Token`), security headers, magic-byte upload validation, and `security_audit_log`.
- **Excel Import, BOM Cost Calculator & Multi-Sheet Export**:
  - Interactive column mapping, dry-run validation preview, and atomic import across all 9 built-in types + every active dynamic template.
  - Read-only BOM cost calculator (`/bom`) and multi-sheet `.xlsx` inventory/transaction exports with formula-injection protection.

---

## Local Development Quick Start

1. **Install Python dependencies**:
   ```bash
   pip install -r requirements.txt
   ```
2. **Configure PostgreSQL** in [db_config.yaml](db_config.yaml) (defaults to `localhost:5432`, database `IMS_db`, user `postgres`) or via `IMS_DB_*` environment variables.
3. **Initialize schema, triggers, and 4 system roles**:
   ```bash
   python database_init.py
   ```
4. **Start the application** (listens on `127.0.0.1:5000` by default):
   ```bash
   python run.py
   ```
5. **Run the 18-suite end-to-end integration tests** (uses isolated `IMS_test_db`):
   ```bash
   python -m unittest discover -s tests -v
   ```

---

## Documentation

- **System Architecture, 21-Table Schema & Live ERD**: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Deployment Overview & Scripts**: [deployment/README.md](deployment/README.md)
- **Multi-Instance Docker Deployment Architecture**: [deployment/docs/DEPLOYMENT_ARCHITECTURE.md](deployment/docs/DEPLOYMENT_ARCHITECTURE.md)
- **Ubuntu 22.04 VPS Production Runbook**: [deployment/docs/VPS_DEPLOYMENT_GUIDE.md](deployment/docs/VPS_DEPLOYMENT_GUIDE.md)
