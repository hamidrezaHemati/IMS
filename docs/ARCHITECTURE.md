# Inventory Management System (IMS) — Architecture & Reference

This document describes the system topology, multi-table item specification database architecture and ERD, business logic, core infrastructure modules, HTTP routes, and service layer of the Inventory Management System (IMS).

---

## 1. System Topology & Architecture Overview

IMS is a modular Flask + PostgreSQL web application with a Vanilla ES6 / CSS responsive frontend (no Node.js build pipeline required). Business logic is decoupled from HTTP request handling, and stock, valuation, and item-specification consistency are enforced directly by PostgreSQL constraints and triggers.

### Repository Layout

```text
IMS/
├── run.py                          # Application entry point (starts Flask on IMS_HOST:IMS_PORT)
├── database_init.py                # PostgreSQL database, multi-table schema, triggers, and seed initializer
├── db_config.yaml                  # Default PostgreSQL connection settings (IMS_db)
├── requirements.txt                # Python dependencies (Flask, psycopg2-binary, PyYAML, openpyxl)
├── data/
│   └── sample_data.xlsx            # Sample 10-item initial electronic inventory workbook
├── docs/
│   ├── ARCHITECTURE.md             # This architecture reference
│   └── data base desgin/
│       └── IMS_ERD_V-0.1.drawio.png
├── tests/
│   └── test_ims.py                 # End-to-end integration tests against isolated IMS_test_db
└── ims/
    ├── __init__.py                 # create_app() factory, JSON provider, global error handlers
    ├── config.py                   # YAML/env DB config and Flask secret/upload config
    ├── db.py                       # ThreadedConnectionPool wrapper, AppError, PG error translation
    ├── auth.py                     # Session auth, login_required decorator, role helpers
    ├── item_specs.py               # Centralized spec definitions, mm validation, Farsi labels, formatting
    ├── jalali.py                   # Jalali calendar formatting & Tehran-timezone filtering helpers
    ├── utils.py                    # Input normalization, mm/integer/price parsing, .xlsx upload helpers
    ├── routes/                     # Flask Blueprints (HTML pages + REST JSON / Excel APIs)
    ├── services/                   # Domain logic, SQL queries, multi-type Excel import/BOM/export engines
    ├── templates/                  # Jinja2 HTML pages extending base.html (right-aligned sidebar)
    └── static/                     # Modular CSS design system and ES6 page/spec_ui JS modules
```

### Request & Data Flow Topology

```mermaid
flowchart TD
    User["Browser UI (Desktop & Mobile Right-Sidebar Layout)"] --> AppFactory["Flask App Factory (ims/__init__.py)"]
    AppFactory --> AuthGuard["Session Auth Guard (ims/auth.py)"]
    AuthGuard --> PageRoutes["HTML Blueprint (ims/routes/pages.py)"]
    AuthGuard --> ApiRoutes["REST & Excel Blueprints (ims/routes/api_*.py)"]

    PageRoutes --> Templates["Jinja2 Templates & ES6 Modules (spec_ui.js)"]
    ApiRoutes --> Utils["Input & Spec Helpers (ims/utils.py, ims/item_specs.py)"]
    ApiRoutes --> Services["Service Layer (ims/services/*_service.py)"]

    Services --> ExcelEngine["openpyxl Multi-Sheet & Template Engine"]
    ExcelEngine --> Uploads["Temp Upload Store (instance/uploads)"]

    Services --> DbLayer["Database Pool & Error Mapper (ims/db.py)"]
    Config["YAML & Env Config (ims/config.py)"] --> DbLayer
    Config --> AppFactory

    DbLayer --> Postgres["PostgreSQL (IMS_db Shared Core + 6 Spec Tables & Triggers)"]
```

---

## 2. Multi-Table Database Architecture & ERD

The primary schema reference is [database_init.py](file:///e:/works/YaraSystem/IMS%20-%20inventory%20management%20system/IMS/database_init.py). The `item` table holds shared component metadata (`id`, `item_code`, `category_id`, `location`, `description`, `created_at`), while type-specific technical attributes live in eight strict `1:1` specification tables (`ON DELETE CASCADE`, `ON UPDATE RESTRICT`) keyed by `item_id` as `PRIMARY KEY`:

- **`electronic_item`** (`Electronic > *`): `model` (nullable), `package_size`, `mounting_type` (`SMD`/`DIP`), `voltage`, `material`.
- **`spacer`** (`Mechanical > Spacer`): `diameter` (`NUMERIC(10,3) > 0`), `length` (`NUMERIC(10,3) > 0`), `material` (`STAINLESS_STEEL`/`PLASTIC`), `spacer_type` (`F`/`H`).
- **`screw`** (`Mechanical > Screw`): `diameter`, `length`, `material` (`STAINLESS_STEEL`/`BLACK`/`WHITE`), `head_type` (`سرخزینه`, `آلنی`, `قارچی`, `مغزی`), `drive_type` (`چهارسو`, `آلنی`).
- **`nut`** (`Mechanical > Nut`): `diameter`, `material` (`STAINLESS_STEEL`/`IRON`/`PLASTIC`).
- **`washer`** (`Mechanical > Washer`): `diameter`, `material` (`PAPER`/`STAINLESS_STEEL`/`IRON`/`PLASTIC`), `washer_type` (`PLAIN`/`SPRING`).
- **`o_ring`** (`Mechanical > O-Ring`): `inner_diameter`, `outer_diameter` (`CHECK (outer_diameter > inner_diameter)`), `cross_section NUMERIC(10,3) GENERATED ALWAYS AS ((outer_diameter - inner_diameter) / 2) STORED`, `material` (`NBR`/`VITON`/`SILICONE`).
- **`custom_part`** (`ساختگی > *`): `name` (`VARCHAR(150) NOT NULL`), `material` (free text `VARCHAR(100) NULL`), optional design files stored on disk (`pdf_file`, `pdf_original_name`, `step_file`, `step_original_name`).
- **`assembled_item`** (`اسمبلی > *`): `name` (`VARCHAR(150) NOT NULL`), paired with relational child tables **`assembled_item_component`** (BOM component `item_id` + `quantity > 0` with recursive cycle prevention) and **`assembled_item_unit`** (per-unit unique `serial_number`, `status` in `IN_STOCK`/`OUT`/`SCRAPPED`, computed `unit_cost`, and `build_transaction_id`/`out_transaction_id`).

### Entity-Relationship Diagram

```mermaid
erDiagram
    role {
        BIGINT id PK
        VARCHAR name UK
        TEXT description
        TIMESTAMPTZ created_at
    }

    app_user {
        BIGINT id PK
        BIGINT role_id FK
        VARCHAR first_name
        VARCHAR last_name
        VARCHAR user_name UK
        TEXT password_hash
        TIMESTAMPTZ created_at
    }

    user_role_assignment {
        BIGINT id PK
        BIGINT user_id FK
        BIGINT role_id FK
        TIMESTAMPTZ assigned_at
    }

    category {
        BIGINT id PK
        BIGINT parent_id FK
        VARCHAR name
        VARCHAR spec_type
        TEXT description
    }

    item {
        BIGINT id PK
        VARCHAR item_code UK
        BIGINT category_id FK
        VARCHAR location
        TEXT description
        TIMESTAMPTZ created_at
    }

    electronic_item {
        BIGINT item_id PK
        VARCHAR model
        VARCHAR package_size
        VARCHAR mounting_type
        VARCHAR voltage
        VARCHAR material
    }

    spacer {
        BIGINT item_id PK
        NUMERIC diameter
        NUMERIC length
        VARCHAR material
        VARCHAR spacer_type
    }

    screw {
        BIGINT item_id PK
        NUMERIC diameter
        NUMERIC length
        VARCHAR material
        VARCHAR head_type
        VARCHAR drive_type
    }

    nut {
        BIGINT item_id PK
        NUMERIC diameter
        VARCHAR material
    }

    washer {
        BIGINT item_id PK
        NUMERIC diameter
        VARCHAR material
        VARCHAR washer_type
    }

    o_ring {
        BIGINT item_id PK
        NUMERIC inner_diameter
        NUMERIC outer_diameter
        NUMERIC cross_section
        VARCHAR material
    }

    custom_part {
        BIGINT item_id PK
        VARCHAR name
        VARCHAR material
        TEXT pdf_file
        VARCHAR pdf_original_name
        TEXT step_file
        VARCHAR step_original_name
    }

    assembled_item {
        BIGINT item_id PK
        VARCHAR name
    }

    assembled_item_component {
        BIGINT id PK
        BIGINT assembled_item_id FK
        BIGINT component_item_id FK
        BIGINT quantity
    }

    assembled_item_unit {
        BIGINT id PK
        BIGINT assembled_item_id FK
        VARCHAR serial_number UK
        VARCHAR status
        NUMERIC unit_cost
        BIGINT build_transaction_id FK
        BIGINT out_transaction_id FK
        TIMESTAMPTZ created_at
        VARCHAR created_at_jalali
        TEXT notes
    }

    inventory {
        BIGINT id PK
        BIGINT item_id UK
        BIGINT quantity
        NUMERIC weighted_avg_cost
        NUMERIC last_purchase_cost
        TIMESTAMPTZ updated_at
    }

    inventory_transaction {
        BIGINT id PK
        BIGINT user_id FK
        BIGINT item_id FK
        BIGINT quantity
        VARCHAR transaction_type
        NUMERIC price
        BIGINT stock_before
        BIGINT stock_after
        NUMERIC unit_cost_snapshot
        NUMERIC wac_after
        NUMERIC lpc_after
        NUMERIC transaction_cost_snapshot
        TIMESTAMPTZ created_at
        VARCHAR created_at_jalali
        TEXT description
    }

    role ||--o{ app_user : "primary role_id"
    app_user ||--o{ user_role_assignment : "assigned"
    role ||--o{ user_role_assignment : "role mappings"
    category ||--o{ category : "parent_id (self hierarchy)"
    category ||--o{ item : "categorizes"
    item ||--o| electronic_item : "1:1 specs"
    item ||--o| spacer : "1:1 specs"
    item ||--o| screw : "1:1 specs"
    item ||--o| nut : "1:1 specs"
    item ||--o| washer : "1:1 specs"
    item ||--o| o_ring : "1:1 specs"
    item ||--o| custom_part : "1:1 specs + CAD/PDF files"
    item ||--o| assembled_item : "1:1 specs"
    assembled_item ||--o{ assembled_item_component : "BOM recipe"
    item ||--o{ assembled_item_component : "used as component"
    assembled_item ||--o{ assembled_item_unit : "serialized units"
    item ||--|| inventory : "1:1 auto-created by trigger"
    app_user ||--o{ inventory_transaction : "records"
    item ||--o{ inventory_transaction : "stock movements"
```

### Initial Categories (`seed_initial_data`)
- Fresh database initialization leaves the `category` table empty (seeding only `role`, `app_user`, and `user_role_assignment`). Categories and subcategories are created automatically from Excel initial imports in any language (Persian, English, or mixed) or created manually via `/inventory`, `/transactions/new`, or `/api/categories`.

### PostgreSQL Triggers (`database_init.py`)

| Trigger Name | Event | Trigger Function | Responsibility |
| :--- | :--- | :--- | :--- |
| `trg_create_inventory_for_item` | `AFTER INSERT ON item` | `fn_create_inventory_for_item()` | Inserts matching `inventory(quantity=0, weighted_avg_cost=NULL, last_purchase_cost=NULL)` row. |
| `trg_validate_item_category` | `BEFORE INSERT OR UPDATE OF category_id ON item` | `fn_validate_item_category()` | Ensures `item.category_id` maps cleanly to a valid leaf spec type and prevents incompatible category moves when a spec row exists. |
| `trg_validate_*_spec` (all 6 tables) | `BEFORE INSERT OR UPDATE ON <spec_table>` | `fn_validate_spec_row()` | Verifies the parent item's `category_id` resolves to that spec table AND guarantees no row for the same `item_id` exists in any of the other 5 spec tables. |
| `trg_prepare_inventory_transaction` | `BEFORE INSERT ON inventory_transaction` | `fn_prepare_inventory_transaction()` | Validates type/qty/price, locks `inventory` via `SELECT ... FOR UPDATE`, blocks negative stock, sets `stock_before`, `stock_after`, `unit_cost_snapshot`, `created_at`, and `created_at_jalali` (via `fn_to_jalali_timestamp()`). |
| `trg_apply_inventory_transaction` | `AFTER INSERT ON inventory_transaction` | `fn_apply_inventory_transaction()` | Updates `inventory.quantity`, recomputes `weighted_avg_cost`, updates `last_purchase_cost` on `PURCHASE_IN` or priced `OPENING`, and refreshes `updated_at`. |
| `trg_prevent_transaction_update` / `trg_prevent_transaction_delete` | `BEFORE UPDATE` / `BEFORE DELETE ON inventory_transaction` | `fn_prevent_transaction_mutation()` | Raises an exception so historical transactions remain strictly immutable. |
| `trg_validate_category_hierarchy` | `BEFORE INSERT OR UPDATE OF parent_id, spec_type ON category` | `fn_validate_category_hierarchy()` | Rejects circular hierarchies (`A -> B -> A`), invalid nesting under populated categories, and changing `spec_type` or moving a populated leaf category to root. |

- **`category.spec_type` & Multilingual Categories**: Every leaf subcategory stores an explicit nullable `spec_type` (`electronic_item`, `spacer`, `screw`, `nut`, `washer`, `o_ring`). During Excel import or manual category creation, category and subcategory names can be written in Persian, English, or mixed scripts (e.g. `مکانیک > پیچ` or `Mechanical > Screw`) and are automatically created and bound to that flow's `spec_type`. `fn_resolve_category_spec_type()` prioritizes `category.spec_type` and falls back to normalized English/Persian hierarchy names.

---

## 3. Core Business Logic

### Shared Inventory Ledger & Multiple Item Types
- **Shared Stock & Transactions**: All 8 item types share a single `item` identity, a single `inventory` row per item, and a single immutable `inventory_transaction` ledger (`OPENING`, `PURCHASE_IN`, `ADJUSTMENT_IN`, `ASSEMBLY_IN`, `OUT`, `ADJUSTMENT_OUT`, `SCRAP_OUT`, `ASSEMBLY_OUT`).
- **Serialized Assembly Builds (`ASSEMBLY_OUT` + `ASSEMBLY_IN`)**: Building one or more unique serialized units of an `assembled_item` (`POST /api/items/<id>/assemble`) atomically deducts each BOM component via `ASSEMBLY_OUT` (with assembly `item_code` + `serial_number` in `description`), calculates `unit_cost = SUM(component_qty * component_wac)` (or `NULL` if any component lacks WAC), records incoming assembly stock via `ASSEMBLY_IN`, and inserts unique `assembled_item_unit` rows.
- **Custom Design Files**: `custom_part` items support `.pdf` drawing and `.step`/`.stp` 3D CAD attachments stored under `instance/item_files/<item_id>/` and served via `/api/items/<id>/files/{pdf,step}`.
- **Dimensions & Measurements**: Mechanical dimensions (`diameter`, `length`, `inner_diameter`, `outer_diameter`, `cross_section`) are always stored as strict numeric `NUMERIC(10,3)` values representing millimeters (`mm`). String labels like `M5` or `10mm` are rejected; `o_ring.cross_section` is read-only / PostgreSQL-generated.
- **Currency**: All monetary inputs and database values (`price`, `weighted_avg_cost`, `last_purchase_cost`, snapshots) are denominated in Iranian Rial (IRR); the UI displays both Rial and Toman equivalents (`1 Toman = 10 Rials`), using `قیمت میانگین`.

### Type-Aware Excel Import, Templates & Multi-Sheet Export
1. **Eight Independent Import Flows (`/excel`)**: Each component type (`electronic_item`, `screw`, `nut`, `spacer`, `washer`, `o_ring`, `custom_part`, `assembled_item`) has an independent upload dropzone, downloadable styled template (`GET /api/import/template/<item_type>`), interactive column mapping UI, dry-run validation preview, and atomic row confirmation (`item` + matching spec table + optional `OPENING` transaction).
2. **Inventory & Transaction Exports (`/reports`, `/transactions`)**:
   - Single-type inventory export produces a single formatted worksheet with that type's specific technical headers (in `mm` for mechanical specs) + shared inventory columns.
   - Multi-type inventory export automatically generates one `.xlsx` workbook with separate worksheets per present component type (`Electronic Items`, `Screws`, `Nuts`, `Spacers`, `Washers`, `O-Rings`, `Custom Parts`, `Assembled Items`).
   - Supports **Point-in-Time Historical Inventory (`as_of_date`)** using stored `wac_after`, `lpc_after`, and `stock_after` ledger snapshots on `inventory_transaction` to preview and export exact end-of-day stock & Rial/Toman valuations for any Jalali date.
   - All timestamps and filename suffixes use Jalali dates (`created_at_jalali`).

### Read-Only BOM Cost Calculator (`/bom`)
- Strictly read-only across all item types: matches `item_code` across `item` joined with all 6 spec tables, outputs `item_type`, `spec_summary`, `Available`/`Insufficient`/`Out of Stock`/`Unknown`, `Decimal` WAC and Last Purchase costs (marked `Incomplete` when any component lacks cost), and exports a 3-sheet styled report (`BOM Cost Summary`, `Inventory Availability` with `Item Type` + `Specifications`, and `Invalid & Ignored Rows`).

### Role-Based Access Control (`admin` vs. `employee`)
- **`admin` only**: `/excel` and `/api/import/*` (including templates), `/users` and `POST /api/users`, editing/deleting categories (`PUT`/`DELETE`), and role assignments.
- **`employee` & `admin`**: Dashboard, Inventory & Specs CRUD, Transactions & Bulk Cart (with quick `+ افزودن قطعه` / `+ افزودن دسته‌بندی`), read-only BOM Calculator, Transactions History & Excel export, Stock Preview & Excel export (`/reports`), and personal Settings (`/settings`).

---

## 4. Core Infrastructure & Routes (`ims/`)

| Layer | Key Files & Endpoints |
| :--- | :--- |
| **Schema & Config** | [database_init.py](file:///e:/works/YaraSystem/IMS%20-%20inventory%20management%20system/IMS/database_init.py), [ims/__init__.py](file:///e:/works/YaraSystem/IMS%20-%20inventory%20management%20system/IMS/ims/__init__.py), [ims/config.py](file:///e:/works/YaraSystem/IMS%20-%20inventory%20management%20system/IMS/ims/config.py), [ims/db.py](file:///e:/works/YaraSystem/IMS%20-%20inventory%20management%20system/IMS/ims/db.py) |
| **Shared Domain Utilities** | [ims/item_specs.py](file:///e:/works/YaraSystem/IMS%20-%20inventory%20management%20system/IMS/ims/item_specs.py), [ims/utils.py](file:///e:/works/YaraSystem/IMS%20-%20inventory%20management%20system/IMS/ims/utils.py), [ims/jalali.py](file:///e:/works/YaraSystem/IMS%20-%20inventory%20management%20system/IMS/ims/jalali.py), [ims/auth.py](file:///e:/works/YaraSystem/IMS%20-%20inventory%20management%20system/IMS/ims/auth.py) |
| **HTML Pages (`pages.py`)** | `GET /login`, `/`, `/inventory`, `/transactions/new`, `/bom`, `/transactions`, `/reports`, `/excel` (admin), `/users` (admin), `/settings` |
| **Items API (`api_items.py`)** | `GET /api/items/spec-schema`, `GET/POST /api/items`, `GET /api/items/filter-options`, `GET/PUT /api/items/<id>`, `POST/GET/DELETE /api/items/<id>/files/<kind>`, `POST /api/items/<id>/assemble` |
| **Categories & Auth APIs** | `/api/categories/*`, `/api/auth/*`, `/api/roles`, `/api/users/*` |
| **Transactions & Dashboard APIs** | `/api/transactions`, `/api/transactions/bulk`, `/api/dashboard/summary`, `/api/reports/analytics` |
| **Import, BOM & Export APIs** | `GET /api/import/template/<item_type>`, `POST /api/import/{upload,inspect,preview,confirm}`, `POST /api/bom/{inspect,calculate,export}`, `GET /api/export/{inventory,transactions}` |
| **Frontend Spec Module** | [ims/static/js/spec_ui.js](file:///e:/works/YaraSystem/IMS%20-%20inventory%20management%20system/IMS/ims/static/js/spec_ui.js) (dynamic form rendering, live O-ring `cross_section`, type badges, category-aware filter controls) |
