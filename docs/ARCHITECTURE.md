# Inventory Management System (IMS) — Architecture & Reference

This document describes the system topology, hybrid 21-table PostgreSQL schema and Entity-Relationship Diagram (ERD), dynamic specification template engine, business logic, 4-role RBAC model, security hardening, HTTP routes, and service layer of the **Inventory Management System (IMS)**.

---

## 1. System Topology & Architecture Overview

IMS is a modular Flask + PostgreSQL web application with a Vanilla ES6 / CSS RTL responsive frontend (no Node.js build pipeline required) and multi-instance Docker deployment support. Business logic is decoupled from HTTP request handling, while stock levels, valuation snapshots, item-specification exclusivity, and assembly BOM integrity are enforced directly by PostgreSQL constraints and triggers.

### Repository Layout

```text
IMS/
├── run.py                          # Local dev entry point (starts Flask on IMS_HOST:IMS_PORT)
├── wsgi.py                         # Production Gunicorn WSGI entry point
├── gunicorn.conf.py                # Low-memory Gunicorn gthread configuration (1 worker x 4 threads)
├── Dockerfile                      # Production python:3.12-slim-bookworm image with baked company branding
├── docker-compose.yml              # Parameterized per-company Docker Compose stack (db + app)
├── docker-entrypoint.sh            # Startup secret validation, DB wait, database_init.py, Gunicorn exec
├── database_init.py                # Idempotent PostgreSQL 21-table schema, triggers, & 4-role seed initializer
├── db_config.yaml                  # Default local PostgreSQL connection settings (IMS_db)
├── requirements.txt                # Python dependencies (Flask, gunicorn, psycopg2-binary, PyYAML, openpyxl)
├── data/
│   └── sample_data.xlsx            # Sample initial electronic inventory workbook
├── deployment/                     # Multi-instance Docker, branding profiles, Nginx proxy, & ops scripts
│   ├── README.md
│   ├── branding/                   # Company logos & brand.yaml themes (afra, company-template)
│   ├── instances/                  # Environment templates (afra.env.example)
│   ├── nginx/                      # Shared central reverse proxy + on-demand Certbot (ims-proxy)
│   ├── scripts/                    # Lifecycle, backup/restore, and SSL automation scripts
│   └── docs/                       # DEPLOYMENT_ARCHITECTURE.md & VPS_DEPLOYMENT_GUIDE.md
├── docs/
│   ├── ARCHITECTURE.md             # This canonical architecture & live ERD reference
│   └── data base desgin/           # Archived early design drafts (V-0.1 / V-0.5)
├── tests/
│   └── test_ims.py                 # 18 end-to-end integration tests against isolated IMS_test_db
└── ims/
    ├── __init__.py                 # create_app() factory, ProxyFix, JSON provider, /api/health, error handlers
    ├── config.py                   # YAML/env DB config, pool/proxy/branding/upload configuration
    ├── db.py                       # ThreadedConnectionPool wrapper, AppError, PG error translation
    ├── auth.py                     # Session auth, token_version check, 4-role RBAC helpers & decorators
    ├── branding.py                 # Company brand.yaml + env loader, CSS shade generator, /brand/theme.css
    ├── security.py                 # CSRF, LoginRateLimiter, security headers, audit logger, safe Excel/URL helpers
    ├── item_specs.py               # Built-in spec schemas, mm/enum validation, merged built-in + dynamic registry
    ├── jalali.py                   # Jalali calendar formatting & Tehran-timezone filtering helpers
    ├── utils.py                    # Input normalization, mm/integer/price parsing, .xlsx upload helpers
    ├── routes/                     # Flask Blueprints (pages.py + api_{auth,bom,categories,dashboard,export,import,items,spec_templates,transactions}.py)
    ├── services/                   # Domain logic, SQL queries, dynamic template engine, multi-sheet Excel import/BOM/export
    ├── templates/                  # Jinja2 HTML pages extending base.html (RTL right-aligned sidebar)
    └── static/                     # Modular CSS design system and ES6 modules (spec_ui.js + pages/*.js)
```

### Request & Data Flow Topology

```mermaid
flowchart TD
    User["Browser UI (RTL Right-Sidebar Layout)"] --> AppFactory["Flask App Factory (ims/__init__.py + ProxyFix)"]
    AppFactory --> Security["Security & Branding (ims/security.py, ims/branding.py)"]
    Security --> AuthGuard["Session & 4-Role RBAC Guard (ims/auth.py)"]
    AuthGuard --> PageRoutes["HTML Blueprint (ims/routes/pages.py)"]
    AuthGuard --> ApiRoutes["REST & Excel Blueprints (ims/routes/api_*.py)"]

    PageRoutes --> Templates["Jinja2 Templates & ES6 Modules (spec_ui.js)"]
    ApiRoutes --> Utils["Spec Registry & Validators (ims/item_specs.py, ims/utils.py)"]
    ApiRoutes --> Services["Service Layer (ims/services/*_service.py)"]

    Services --> SpecEngine["Hybrid Dynamic Template Engine (spec_template_service.py)"]
    Services --> ExcelEngine["openpyxl Multi-Sheet & Dynamic Template Engine"]
    ExcelEngine --> Uploads["Temp Upload Store (uploads / item_files)"]

    Services --> DbLayer["Database Pool & Error Mapper (ims/db.py)"]
    SpecEngine --> DbLayer
    Config["YAML & Env Config (ims/config.py)"] --> DbLayer
    Config --> AppFactory

    DbLayer --> Postgres["PostgreSQL (21 Tables: Core + 9 Built-in Spec Tables + Hybrid Dynamic JSONB + Triggers)"]
```

---

## 2. Hybrid Multi-Table Database Architecture & ERD

The authoritative schema definition lives in [database_init.py](../database_init.py). The schema comprises **21 PostgreSQL tables** grouped across four domains:

### 2.1 Core Auth & Security Audit Tables (4 Tables)
- **`role`**: Stores the 4 seeded system roles (`admin`, `warehouse_manager`, `accountant`, `employee`).
- **`app_user`**: User identity (`id`, `role_id`, `first_name`, `last_name`, `user_name`), salted `scrypt`/`pbkdf2` `password_hash`, `is_active` deactivation flag, and `token_version` (incremented on deactivation, role change, password change, or admin password reset to invalidate active sessions immediately).
- **`user_role_assignment`**: Relational mapping between `app_user` and `role`.
- **`security_audit_log`**: Append-only audit log of authentication, user lifecycle, file operations, CSRF blocks, and dynamic template changes with Tehran Jalali timestamps (`created_at_jalali`).

### 2.2 Shared Catalog & Immutable Ledger Tables (4 Tables)
- **`category`**: Unlimited hierarchical `parent_id` tree. Leaf categories store an explicit nullable `spec_type VARCHAR(60)` constrained by `chk_category_spec_type` to either one of the **9 built-in types** or a dynamic template key matching `^dyn_[a-z][a-z0-9_]{1,55}$`.
- **`item`**: Shared component identity (`id`, `item_code`, `category_id`, `location`, `description`, `created_at`) across every built-in and dynamic item type.
- **`inventory`**: Strict `1:1` live stock and valuation state per item (`quantity >= 0`, `weighted_avg_cost`, `last_purchase_cost`, `updated_at`), auto-created by trigger when an `item` is inserted.
- **`inventory_transaction`**: Strictly immutable ledger (`OPENING`, `PURCHASE_IN`, `ADJUSTMENT_IN`, `ASSEMBLY_IN`, `OUT`, `ADJUSTMENT_OUT`, `SCRAP_OUT`, `ASSEMBLY_OUT`) recording `stock_before`, `stock_after`, `unit_cost_snapshot`, `wac_after`, `lpc_after`, stored generated `transaction_cost_snapshot = quantity::NUMERIC * unit_cost_snapshot`, and `created_at_jalali`.

### 2.3 Nine Built-In `1:1` Specification Tables & Assembly BOM Child Tables (11 Tables)
Every built-in spec table enforces strict `1:1` ownership keyed by `item_id PRIMARY KEY REFERENCES item(id) ON DELETE CASCADE ON UPDATE RESTRICT`:

- **`electronic_item`** (`Electronic > *`): `model` (nullable), `package_size`, `mounting_type` (`SMD`/`DIP`), `voltage`, `material`.
- **`spacer`** (`Mechanical > Spacer`): `diameter` (`NUMERIC(10,3) > 0`), `length` (`NUMERIC(10,3) > 0`), `material` (`STAINLESS_STEEL`/`PLASTIC`), `spacer_type` (`F`/`H`).
- **`screw`** (`Mechanical > Screw`): `diameter` (`> 0`), `length` (`> 0`), `material` (`STAINLESS_STEEL`/`BLACK`/`WHITE`), `head_type` (`'سرخزینه'`, `'آلنی'`, `'قارچی'`, `'مغزی'`, `'شش ضلعی'`), `drive_type` (`'چهارسو'`, `'آلنی'`).
- **`nut`** (`Mechanical > Nut`): `diameter` (`> 0`), `material` (`STAINLESS_STEEL`/`IRON`/`PLASTIC`).
- **`washer`** (`Mechanical > Washer`): `inner_diameter` (`NUMERIC(10,3) > 0`), `outer_diameter` (`NUMERIC(10,3)`, `CHECK (outer_diameter > inner_diameter)`, indexed via `idx_washer_dims`), `washer_type` (`PLAIN`/`SPRING`), `material` (`STAINLESS_STEEL`/`IRON`/`PLASTIC`/`PAPER`).
- **`o_ring`** (`Mechanical > O-Ring`): `inner_diameter` (`> 0`), `outer_diameter` (`CHECK (outer_diameter > inner_diameter)`), stored generated `cross_section = (outer_diameter - inner_diameter) / 2`, `material` (`NBR`/`VITON`/`SILICONE`).
- **`angle_bar`** (`Mechanical > Angle Bar` / `نبشی`): `length` (`NUMERIC(10,3) > 0`), `width` (`NUMERIC(10,3) > 0`), `material` (`ALUMINUM`/`IRON`/`PLASTIC`), indexed via `idx_angle_bar_dims`.
- **`custom_part`** (`ساختگی > *`): `name` (`VARCHAR(150) NOT NULL`), `material` (`VARCHAR(100) NULL`), optional drawings/CAD attachments stored on disk (`pdf_file`, `pdf_original_name`, `step_file`, `step_original_name`).
- **`assembled_item`** (`اسمبلی > *`): `name` (`VARCHAR(150) NOT NULL`), paired with two relational child tables:
  - **`assembled_item_component`**: BOM recipe linking `assembled_item_id` -> `component_item_id` (`quantity > 0`, `assembled_item_id <> component_item_id`, recursive cycle-prevention trigger).
  - **`assembled_item_unit`**: Serialized unit tracking (`serial_number UNIQUE`, `status IN ('IN_STOCK', 'OUT', 'SCRAPPED')`, `unit_cost`, `build_transaction_id`, `out_transaction_id`, `created_at_jalali`, `notes`).

### 2.4 Hybrid Dynamic Specification Engine Tables (2 Tables)
To support new mechanical or custom part families (e.g., `ball_bearing` / `بلبرینگ`) without schema migrations, code changes, or container redeployment, IMS uses a hybrid JSONB schema-plus-storage pair:

- **`spec_template`**: Stores administrator-defined item type definitions (`id`, `type_key VARCHAR(60) UNIQUE` matching `^dyn_[a-z][a-z0-9_]{1,55}$`, `label_fa`, `label_en`, `root_category`, `default_subcategory`, `sheet_name VARCHAR(31) UNIQUE`, `fields_schema JSONB`, `validation_rules JSONB`, `description`, `created_at`, `updated_at`).
- **`dynamic_item_spec`**: Strict `1:1` specification row per dynamic-type item (`item_id PRIMARY KEY FK -> item(id)`, `template_id FK -> spec_template(id) ON DELETE RESTRICT`, `specs JSONB`), indexed by `idx_dynamic_item_spec_template` and `idx_dynamic_item_spec_gin` (`USING GIN (specs jsonb_path_ops)`).

### Entity-Relationship Diagram (All 21 Tables)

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
        BOOLEAN is_active
        INT token_version
        TIMESTAMPTZ created_at
    }

    user_role_assignment {
        BIGINT id PK
        BIGINT user_id FK
        BIGINT role_id FK
        TIMESTAMPTZ assigned_at
    }

    security_audit_log {
        BIGINT id PK
        VARCHAR event_type
        BIGINT user_id FK
        VARCHAR user_name
        VARCHAR ip_address
        VARCHAR user_agent
        BOOLEAN success
        TEXT details
        TIMESTAMPTZ created_at
        VARCHAR created_at_jalali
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
        NUMERIC inner_diameter
        NUMERIC outer_diameter
        VARCHAR washer_type
        VARCHAR material
    }

    o_ring {
        BIGINT item_id PK
        NUMERIC inner_diameter
        NUMERIC outer_diameter
        NUMERIC cross_section
        VARCHAR material
    }

    angle_bar {
        BIGINT item_id PK
        NUMERIC length
        NUMERIC width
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

    spec_template {
        BIGINT id PK
        VARCHAR type_key UK
        VARCHAR label_fa
        VARCHAR label_en
        VARCHAR root_category
        VARCHAR default_subcategory
        VARCHAR sheet_name UK
        JSONB fields_schema
        JSONB validation_rules
        TEXT description
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }

    dynamic_item_spec {
        BIGINT item_id PK
        BIGINT template_id FK
        JSONB specs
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
    app_user ||--o{ security_audit_log : "audited actor"
    category ||--o{ category : "parent_id hierarchy"
    category ||--o{ item : "categorizes"
    item ||--o| electronic_item : "1:1 specs"
    item ||--o| spacer : "1:1 specs"
    item ||--o| screw : "1:1 specs"
    item ||--o| nut : "1:1 specs"
    item ||--o| washer : "1:1 specs"
    item ||--o| o_ring : "1:1 specs"
    item ||--o| angle_bar : "1:1 specs"
    item ||--o| custom_part : "1:1 specs and files"
    item ||--o| assembled_item : "1:1 specs"
    assembled_item ||--o{ assembled_item_component : "BOM recipe"
    item ||--o{ assembled_item_component : "used as component"
    assembled_item ||--o{ assembled_item_unit : "serialized units"
    inventory_transaction ||--o{ assembled_item_unit : "build/out tx"
    item ||--o| dynamic_item_spec : "1:1 dynamic JSONB"
    spec_template ||--o{ dynamic_item_spec : "defines schema"
    item ||--|| inventory : "1:1 auto-created"
    app_user ||--o{ inventory_transaction : "records"
    item ||--o{ inventory_transaction : "stock movements"
```

### Initial Seeding (`seed_initial_data`) & Idempotent Migrations
- Fresh database initialization seeds all **4 system roles** (`admin`, `warehouse_manager`, `accountant`, `employee`) plus the initial active `admin` user (`IMS_ADMIN_PASSWORD` / default `admin1234` in local dev) in `role`, `app_user`, and `user_role_assignment`, leaving `category` empty so categories are created organically via Excel initial imports or UI category forms.
- Re-running `database_init.py` on an existing database is idempotent: it safely widens `category.spec_type` to `VARCHAR(60)` and updates `chk_category_spec_type` via a `DO $$` block without dropping existing data.

### PostgreSQL Triggers (`database_init.py`)

| Trigger Name | Event | Trigger Function | Responsibility |
| :--- | :--- | :--- | :--- |
| `trg_create_inventory_for_item` | `AFTER INSERT ON item` | `fn_create_inventory_for_item()` | Inserts matching `inventory(quantity=0, weighted_avg_cost=NULL, last_purchase_cost=NULL)` row. |
| `trg_validate_item_category` | `BEFORE INSERT OR UPDATE OF category_id ON item` | `fn_validate_item_category()` | Ensures `item.category_id` maps cleanly to a valid leaf spec type (built-in or `dyn_*`) and blocks incompatible category moves when a spec row already exists. |
| `trg_validate_spec_<table_name>` (all 9 built-in spec tables) | `BEFORE INSERT OR UPDATE ON <spec_table>` | `fn_validate_spec_row()` | Verifies the parent item's `category_id` resolves to that spec table AND calls `fn_item_has_other_spec_rows()` to guarantee no row exists in the other 8 built-in tables or `dynamic_item_spec`. |
| `trg_validate_spec_dynamic_item_spec` | `BEFORE INSERT OR UPDATE ON dynamic_item_spec` | `fn_validate_dynamic_spec_row()` | Verifies `category_id` resolves to `spec_template.type_key` and prevents conflict with any built-in spec row. |
| `trg_prevent_in_use_template_delete` | `BEFORE DELETE ON spec_template` | `fn_prevent_in_use_template_delete()` | Blocks deleting a `spec_template` while referenced by any `category.spec_type` or `dynamic_item_spec` row. |
| `trg_validate_assembly_components` | `BEFORE INSERT OR UPDATE ON assembled_item_component` | `fn_validate_assembly_components()` | Prevents self-referencing BOM rows and detects cyclic dependencies recursively via `WITH RECURSIVE`. |
| `trg_prepare_assembled_item_unit` | `BEFORE INSERT ON assembled_item_unit` | `fn_prepare_assembled_item_unit()` | Trims `serial_number`, rejects blanks, and stamps `created_at_jalali` via `fn_to_jalali_timestamp()`. |
| `trg_prepare_inventory_transaction` | `BEFORE INSERT ON inventory_transaction` | `fn_prepare_inventory_transaction()` | Validates type/qty/price, locks `inventory` via `SELECT ... FOR UPDATE`, blocks negative stock, sets `stock_before`, `stock_after`, `unit_cost_snapshot`, `wac_after`, `lpc_after`, and `created_at_jalali`. |
| `trg_apply_inventory_transaction` | `AFTER INSERT ON inventory_transaction` | `fn_apply_inventory_transaction()` | Updates `inventory.quantity`, recomputes `weighted_avg_cost`, updates `last_purchase_cost` on `PURCHASE_IN` or priced `OPENING`, and refreshes `updated_at`. |
| `trg_prevent_transaction_update` / `trg_prevent_transaction_delete` | `BEFORE UPDATE` / `BEFORE DELETE ON inventory_transaction` | `fn_prevent_transaction_mutation()` | Raises an exception so historical transactions remain strictly immutable. |
| `trg_validate_category_hierarchy` | `BEFORE INSERT OR UPDATE OF parent_id, spec_type ON category` | `fn_validate_category_hierarchy()` | Rejects circular hierarchies, invalid nesting under populated categories, and changing `spec_type` or moving a populated leaf category to root. |
| `trg_prepare_security_audit_log` | `BEFORE INSERT ON security_audit_log` | `fn_prepare_security_audit_log()` | Assigns Tehran Jalali timestamp `created_at_jalali` on audit events. |

- **`category.spec_type` & Multilingual Categories**: Every leaf subcategory stores an explicit nullable `spec_type VARCHAR(60)` (`electronic_item`, `spacer`, `screw`, `nut`, `washer`, `o_ring`, `angle_bar`, `custom_part`, `assembled_item`, or `dyn_*`). `fn_resolve_category_spec_type()` prioritizes `category.spec_type` and falls back to normalized English/Persian hierarchy names (including `'angle bar'`/`'نبشی'`, `'screw'`/`'پیچ'`, `'washer'`/`'واشر'`, etc.).

---

## 3. Core Business Logic

### Shared Inventory Ledger & Multiple Item Types
- **Shared Stock & Transactions**: All 9 built-in component types plus any number of administrator-defined dynamic types share a single `item` identity, a single `inventory` row per item, and a single immutable `inventory_transaction` ledger (`OPENING`, `PURCHASE_IN`, `ADJUSTMENT_IN`, `ASSEMBLY_IN`, `OUT`, `ADJUSTMENT_OUT`, `SCRAP_OUT`, `ASSEMBLY_OUT`).
- **Serialized Assembly Builds (`ASSEMBLY_OUT` + `ASSEMBLY_IN`)**: Building unique serialized units of an `assembled_item` (`POST /api/items/<id>/assemble`) atomically deducts each BOM component via `ASSEMBLY_OUT` (recording assembly `item_code` + `serial_number`), computes `unit_cost = SUM(component_qty * component_wac)` (or `NULL` if any component lacks WAC), records incoming assembly stock via `ASSEMBLY_IN`, and inserts unique `assembled_item_unit` rows.
- **Custom Design Files**: `custom_part` items support `.pdf` drawing and `.step`/`.stp` 3D CAD attachments stored under `instance/item_files/<item_id>/` (or `/var/lib/ims/item_files/<item_id>/` in Docker), validated with magic-byte checks and served via `/api/items/<id>/files/{pdf,step}`.
- **Dimensions & Measurements**: Mechanical dimensions (`diameter`, `length`, `width`, `inner_diameter`, `outer_diameter`, `cross_section`, plus dynamic fields of kind `number` with `unit="mm"`) are validated strictly as positive numeric millimeter (`mm`) values; `o_ring.cross_section` is computed read-only by PostgreSQL.
- **Currency**: All monetary inputs and database columns (`price`, `weighted_avg_cost`, `last_purchase_cost`, snapshots) are stored in Iranian Rial (IRR); the UI displays both Rial and Toman equivalents (`1 Toman = 10 Rials`), labeled **`قیمت میانگین`**.

### Hybrid Dynamic Component Types (`/spec-templates`)
- **Zero-Downtime Extensibility**: Administrators (`admin`) can define new part types at runtime via **`انواع قطعات`** (`/spec-templates`, backed by `/api/spec-templates`) without editing source code, running DB migrations, or redeploying containers.
- **Template Schema**: Each template defines a `label_fa`, `label_en`, `type_key` (`dyn_<slug>`), `root_category` (e.g., `Mechanical`), `default_subcategory` (automatically provisioned as a bound `category` pair), Excel `sheet_name` (<= 31 chars, unique), up to 30 `fields_schema` entries across kinds **`text`**, **`number`** (with optional `unit`, e.g. `mm`), and **`enum`** (bilingual dropdown options), plus cross-field **`validation_rules`** (`gt` or `gte` between numeric fields, e.g., `outer_diameter > inner_diameter`).
- **End-to-End Integration**: Active dynamic templates automatically appear in `/api/items/spec-schema` (`spec_ui.js` forms), `/inventory` dynamic filters (`dyn_f_<field>`, `dyn_min_<field>`, `dyn_max_<field>`), `/excel` import/templates, multi-sheet inventory exports, BOM summaries, and PostgreSQL triggers. Deletion is prevented whenever categories or items still reference the template.

### Type-Aware Excel Import, Templates & Multi-Sheet Export
1. **Dynamic + 9 Built-in Import Flows (`/excel`)**: Every built-in type (`electronic_item`, `screw`, `nut`, `spacer`, `washer`, `o_ring`, `angle_bar`, `custom_part`, `assembled_item`) plus every active `spec_template` exposes an independent upload flow, styled downloadable `.xlsx` template (`GET /api/import/template/<item_type>`), interactive column mapping UI, dry-run preview, and atomic confirmation (`item` + spec row + optional `OPENING` transaction). Access is restricted to `admin`, `warehouse_manager`, and `accountant`.
2. **Inventory & Transaction Exports (`/reports`, `/transactions`)**:
   - Single-type inventory export produces a single formatted worksheet tailored to that type's technical headers (in `mm` where applicable) + shared inventory/cost columns.
   - Multi-type inventory export generates one `.xlsx` workbook with separate worksheets per present built-in type (`Electronic Items`, `Screws`, `Nuts`, `Spacers`, `Washers`, `O-Rings`, `Angle Bars`, `Custom Parts`, `Assembled Items`) and each present dynamic type's `sheet_name`.
   - Supports **Point-in-Time Historical Inventory (`as_of_date`)** using stored `wac_after`, `lpc_after`, and `stock_after` ledger snapshots on `inventory_transaction`.
   - All Excel outputs apply formula-injection sanitization (`sanitize_excel_cell`) and Tehran Jalali timestamps (`created_at_jalali`).

### Read-Only BOM Cost Calculator (`/bom`)
- Strictly read-only across all 9 built-in spec tables and `dynamic_item_spec`: matches `item_code`, outputs `item_type`, `spec_summary`, `Available`/`Insufficient`/`Out of Stock`/`Unknown`, and exact `Decimal` `قیمت میانگین` and Last Purchase costs. Calculation (`/api/bom/inspect`, `/api/bom/calculate`) is available to all signed-in roles; Excel report export (`/api/bom/export`) requires `excel_export_required` (`admin`, `warehouse_manager`, `accountant`).

### Four-Role Access Control (RBAC — [ims/auth.py](../ims/auth.py))

| Capability / Area | `admin` (`مدیر سیستم`) | `warehouse_manager` (`مدیر انبار`) | `accountant` (`حسابدار`) | `employee` (`کارمند`) |
| :--- | :---: | :---: | :---: | :---: |
| **Inventory View, Item Create/Edit, CAD Files, Assembly Build** | Yes | Yes | Yes | Yes |
| **Create Categories (`POST /api/categories`)** | Yes | Yes | Yes | Yes |
| **Edit / Delete Categories (`PUT`/`DELETE`)** | Yes | Yes | Yes | No (`403`) |
| **Record Transactions & Bulk Cart (`/transactions/new`)** | Yes | Yes | Yes | Yes |
| **Transactions Visibility Scope (`/transactions`, `/api/dashboard/summary`, `/api/reports/analytics`, `/api/items/<id>`)** | All Users | All Users | All Users | **Own Transactions Only** |
| **View Users Dropdown (`GET /api/users`)** | Yes | Yes | Yes | No (`403`) |
| **Excel Initial Import (`/excel`, `/api/import/*`)** | Yes | Yes | Yes | No (`403`) |
| **Excel Exports & Template Downloads (`/api/export/*`, `/api/bom/export`, `/api/items/assembly-bom-template`)** | Yes | Yes | Yes | No (`403`) |
| **BOM Cost Calculator (View & Calculate)** | Yes | Yes | Yes | Yes |
| **Personal Settings & Own Password (`/settings`, `PUT /api/users/me/password`)** | Yes | Yes | Yes | Yes |
| **User & Role Management (`/users`, `POST/PATCH/reset-password`, `GET /api/audit-logs`)** | Yes | No (`403`) | No (`403`) | No (`403`) |
| **Dynamic Spec Templates Builder (`/spec-templates`, `POST/PUT/DELETE /api/spec-templates`)** | Yes | No (`403`) | No (`403`) | No (`403`) |

### Security & Audit Hardening ([ims/security.py](../ims/security.py))
- **Authentication & Session Revocation**: `scrypt`/`pbkdf2` password hashing, sliding-window `LoginRateLimiter`, `HttpOnly` + `SameSite=Lax` + HTTPS-conditional `Secure` cookies, and per-user `token_version` invalidation on deactivation, password change/reset, or role reassignment.
- **Request & File Safety**: Strict CSRF verification (`Origin`/`Referer` + `X-CSRF-Token`), security response headers (`CSP`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, optional `HSTS`), magic-byte `.xlsx`/`.pdf`/`.step` upload validation, `ProxyFix`, and `security_audit_log` persistence (covering login events, `USER_CREATED`, `USER_ROLE_CHANGED`, `USER_DEACTIVATED`/`USER_REACTIVATED`, `ADMIN_PASSWORD_RESET`, `FILE_*`, `CSRF_REJECTED`, and `SPEC_TEMPLATE_{CREATED,UPDATED,DELETED}`).

---

## 4. Core Infrastructure & Routes (`ims/`)

| Layer | Key Files & Endpoints |
| :--- | :--- |
| **Schema & Config** | [database_init.py](../database_init.py), [ims/\_\_init\_\_.py](../ims/__init__.py) (`GET /api/health`), [ims/config.py](../ims/config.py), [ims/db.py](../ims/db.py), [ims/branding.py](../ims/branding.py) (`GET /brand/theme.css`, `GET /brand/logo`) |
| **Auth, Security & Utilities** | [ims/auth.py](../ims/auth.py), [ims/security.py](../ims/security.py), [ims/item_specs.py](../ims/item_specs.py), [ims/utils.py](../ims/utils.py), [ims/jalali.py](../ims/jalali.py) |
| **HTML Pages (`pages.py`)** | `GET /login`, `/`, `/inventory`, `/transactions/new`, `/bom`, `/transactions`, `/reports`, `/excel` (privileged ops), `/users` (admin), `/spec-templates` (admin), `/settings` |
| **Items & Spec Templates APIs** | `GET /api/items/spec-schema`, `GET/POST /api/items`, `GET /api/items/filter-options`, `GET/PUT /api/items/<id>`, `POST/GET/DELETE /api/items/<id>/files/<kind>`, `GET /api/items/assembly-bom-template` (export permission), `POST /api/items/parse-assembly-bom`, `POST /api/items/<id>/assemble`; `GET /api/spec-templates`, `POST /api/spec-templates` (admin), `PUT/DELETE /api/spec-templates/<id>` (admin) |
| **Categories, Auth & Audit APIs** | `GET/POST /api/categories`, `PUT/DELETE /api/categories/<id>` (privileged ops); `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`, `GET /api/roles`, `GET /api/users` (privileged ops), `POST /api/users` (admin), `PATCH /api/users/<id>/status` (admin), `PATCH /api/users/<id>/role` (admin), `POST /api/users/<id>/reset-password` (admin), `PUT /api/users/me/password`, `GET /api/audit-logs` (admin) |
| **Transactions & Analytics APIs** | `GET/POST /api/transactions`, `POST /api/transactions/bulk`, `GET /api/dashboard/summary`, `GET /api/reports/analytics` (all transaction/analytics views automatically scope to own rows for `employee`) |
| **Import, BOM & Export APIs** | `GET /api/import/template/<item_type>`, `POST /api/import/{upload,inspect,preview,confirm}` (privileged ops); `POST /api/bom/{inspect,calculate}`, `POST /api/bom/export` (export permission); `GET /api/export/{inventory,transactions}` (export permission) |
| **Frontend Spec & Admin UI** | [ims/static/js/spec_ui.js](../ims/static/js/spec_ui.js) (built-in + dynamic field/filter rendering, live O-ring `cross_section`, type badges) & [ims/static/js/pages/spec_templates.js](../ims/static/js/pages/spec_templates.js) (`/spec-templates` template builder UI) |

---

## 5. Automated Integration Test Suite

The end-to-end suite in [tests/test_ims.py](../tests/test_ims.py) provisions an isolated `IMS_test_db` database and verifies all **18 test suites** (`test_01` through `test_18`), covering authentication, category/spec triggers, Excel multi-type imports, CRUD + filtering, mixed cart concurrency & ledger immutability, BOM calculator, exports/analytics, Jalali & historical `as_of_date` snapshots, CAD/PDF files & serialized assemblies, security hardening, multi-company branding/health config, Hex screw + Washer ID/OD + Angle Bar, 4-role RBAC & employee own-transaction isolation, and Hybrid Dynamic Spec Templates end-to-end:

```bash
python -m unittest discover -s tests -v
```
