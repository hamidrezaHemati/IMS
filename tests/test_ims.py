"""Comprehensive end-to-end tests for IMS multi-table specification architecture against PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import BytesIO
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from openpyxl import Workbook, load_workbook
from flask.testing import FlaskClient
import psycopg2
from psycopg2 import sql

import database_init
from ims import create_app
from ims.jalali import (
    format_jalali_date,
    format_jalali_datetime,
    gregorian_to_jalali,
    jalali_to_gregorian,
    parse_filter_date_to_tehran_range,
)
from ims.security import sanitize_next_url


TEST_DB_NAME = "IMS_test_db"


class CSRFTestClient(FlaskClient):
    """Test client wrapper that captures session csrf_token and sends X-CSRF-Token headers."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._csrf_token = None

    def open(self, *args, **kwargs):
        skip_csrf = kwargs.pop("skip_csrf", False)
        method = (kwargs.get("method") or (args[1] if len(args) > 1 else "GET") or "GET").upper()
        if not skip_csrf and self._csrf_token and method not in ("GET", "HEAD", "OPTIONS"):
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault("X-CSRF-Token", self._csrf_token)
            kwargs["headers"] = headers
        resp = super().open(*args, **kwargs)
        if resp.is_json:
            data = resp.get_json(silent=True)
            if isinstance(data, dict) and data.get("csrf_token"):
                self._csrf_token = data["csrf_token"]
        return resp


def _make_xlsx_bytes(headers: list[str], rows: list[list]) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


class IMSEndToEndTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_cfg = database_init.get_connection_kwargs()
        maint_cfg = database_init.get_maintenance_connection_kwargs()

        maint_conn = psycopg2.connect(**maint_cfg)
        maint_conn.autocommit = True
        try:
            with maint_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT pg_terminate_backend(pid)
                      FROM pg_stat_activity
                     WHERE datname = %s AND pid <> pg_backend_pid();
                    """,
                    (TEST_DB_NAME,),
                )
                cur.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(TEST_DB_NAME)))
                cur.execute(
                    sql.SQL("CREATE DATABASE {} ENCODING 'UTF8'").format(sql.Identifier(TEST_DB_NAME))
                )
        finally:
            maint_conn.close()

        test_db_cfg = dict(cls.base_cfg)
        test_db_cfg["dbname"] = TEST_DB_NAME

        app_conn = psycopg2.connect(**test_db_cfg)
        try:
            with app_conn:
                with app_conn.cursor() as cur:
                    database_init.create_tables(cur)
                    database_init.create_triggers(cur)
                    database_init.seed_initial_data(cur)
        finally:
            app_conn.close()

        cls.tmp_instance = tempfile.mkdtemp(prefix="ims_test_instance_")
        os.environ["IMS_DB_NAME"] = TEST_DB_NAME
        cls.app = create_app({
            "TESTING": True,
            "INSTANCE_DIR": cls.tmp_instance,
            "DB_CONFIG": test_db_cfg,
        })
        cls.app.test_client_class = CSRFTestClient
        cls.client = cls.app.test_client()

    @classmethod
    def tearDownClass(cls):
        db = cls.app.extensions.get("db")
        if db:
            db.close()

        os.environ.pop("IMS_DB_NAME", None)
        shutil.rmtree(cls.tmp_instance, ignore_errors=True)

        maint_cfg = database_init.get_maintenance_connection_kwargs()
        maint_conn = psycopg2.connect(**maint_cfg)
        maint_conn.autocommit = True
        try:
            with maint_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT pg_terminate_backend(pid)
                      FROM pg_stat_activity
                     WHERE datname = %s AND pid <> pg_backend_pid();
                    """,
                    (TEST_DB_NAME,),
                )
                cur.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(TEST_DB_NAME)))
        finally:
            maint_conn.close()

    def login_admin(self, client=None):
        c = client or self.client
        resp = c.post("/api/auth/login", json={"user_name": "admin", "password": "Admin@1234"})
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return resp.get_json()["user"]

    def _get_category_by_path(self, full_path: str) -> dict:
        cats = self.client.get("/api/categories").get_json()["categories"]
        matches = [c for c in cats if c["full_path"] == full_path]
        self.assertTrue(matches, f"Category '{full_path}' not found in { [c['full_path'] for c in cats] }")
        return matches[0]

    def _upload_and_import_type(
        self,
        item_type: str,
        xlsx_buf: BytesIO,
        filename: str,
        policy: str = "skip",
        mapping_override: dict | None = None,
    ) -> dict:
        up = self.client.post(
            "/api/import/upload",
            data={"file": (xlsx_buf, filename), "item_type": item_type},
            content_type="multipart/form-data",
        )
        self.assertEqual(up.status_code, 200, up.get_data(as_text=True))
        up_json = up.get_json()
        mapping = dict(up_json["suggested_mapping"])
        if mapping_override:
            mapping.update(mapping_override)

        conf = self.client.post(
            "/api/import/confirm",
            json={
                "upload_id": up_json["upload_id"],
                "item_type": item_type,
                "sheet_name": up_json["selected_sheet"],
                "column_mapping": mapping,
                "existing_policy": policy,
            },
        )
        self.assertEqual(conf.status_code, 200, conf.get_data(as_text=True))
        return conf.get_json()

    def test_01_authentication_and_users(self):
        self.assertEqual(self.client.get("/api/dashboard/summary").status_code, 401)
        page_resp = self.client.get("/")
        self.assertEqual(page_resp.status_code, 302)
        self.assertIn("/login", page_resp.headers["Location"])

        bad = self.client.post("/api/auth/login", json={"user_name": "admin", "password": "wrong"})
        self.assertEqual(bad.status_code, 401)

        user = self.login_admin()
        self.assertEqual(user["user_name"], "admin")
        self.assertEqual(user["role_name"], "admin")
        self.assertTrue(user["is_admin"])

        roles_resp = self.client.get("/api/roles")
        self.assertEqual(roles_resp.status_code, 200)
        role_names = {r["name"] for r in roles_resp.get_json()["roles"]}
        self.assertEqual(role_names, {"admin", "warehouse_manager", "accountant", "employee"})

        created = self.client.post(
            "/api/users",
            json={
                "first_name": "Sara",
                "last_name": "Engineer",
                "user_name": "sara",
                "password": "secret123",
            },
        )
        self.assertEqual(created.status_code, 201)
        sara = created.get_json()["user"]
        self.assertEqual(sara["role_name"], "employee")

        db = self.app.extensions["db"]
        with db.cursor() as cur:
            cur.execute(
                """
                SELECT r.name
                  FROM user_role_assignment ura
                  JOIN role r ON r.id = ura.role_id
                 WHERE ura.user_id = %s;
                """,
                (sara["id"],),
            )
            self.assertEqual(cur.fetchone()["name"], "employee")

        self.client.post("/api/auth/logout")
        sara_login = self.client.post("/api/auth/login", json={"user_name": "sara", "password": "secret123"})
        self.assertEqual(sara_login.status_code, 200)
        self.assertEqual(sara_login.get_json()["user"]["role_name"], "employee")
        self.assertFalse(sara_login.get_json()["user"]["is_admin"])

        pw_upd = self.client.put(
            "/api/users/me/password",
            json={"current_password": "secret123", "new_password": "newpass456"},
        )
        self.assertEqual(pw_upd.status_code, 200)
        self.client.post("/api/auth/logout")
        self.assertEqual(
            self.client.post("/api/auth/login", json={"user_name": "sara", "password": "newpass456"}).status_code,
            200,
        )
        self.client.post("/api/auth/logout")
        self.login_admin()

    def test_02_empty_initial_categories_and_hierarchy_triggers(self):
        self.login_admin()
        cats = self.client.get("/api/categories").get_json()["categories"]
        self.assertEqual(cats, [])

        # Cycle protection via PostgreSQL trigger on a custom category hierarchy
        r_root = self.client.post("/api/categories", json={"name": "CustomRoot"})
        self.assertEqual(r_root.status_code, 201)
        root_id = r_root.get_json()["category"]["id"]

        r1 = self.client.post("/api/categories", json={"name": "CustomGroup", "parent_id": root_id})
        self.assertEqual(r1.status_code, 201)
        grp_id = r1.get_json()["category"]["id"]

        r2 = self.client.post("/api/categories", json={"name": "CustomLeaf", "parent_id": grp_id})
        self.assertEqual(r2.status_code, 201)
        leaf_id = r2.get_json()["category"]["id"]

        cyc = self.client.put(
            f"/api/categories/{grp_id}",
            json={"name": "CustomGroup", "parent_id": leaf_id},
        )
        self.assertEqual(cyc.status_code, 400)
        self.assertIn("cycle", cyc.get_json()["error"].lower())

        del_parent = self.client.delete(f"/api/categories/{grp_id}")
        self.assertEqual(del_parent.status_code, 409)

        self.assertEqual(self.client.delete(f"/api/categories/{leaf_id}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/categories/{grp_id}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/categories/{root_id}").status_code, 200)
        self.assertEqual(self.client.get("/api/categories").get_json()["categories"], [])

    def test_03_multi_type_templates_and_excel_imports(self):
        self.login_admin()

        # Verify /api/items/spec-schema
        schema_resp = self.client.get("/api/items/spec-schema")
        self.assertEqual(schema_resp.status_code, 200)
        schema = schema_resp.get_json()
        self.assertEqual(
            schema["order"],
            [
                "electronic_item",
                "screw",
                "nut",
                "spacer",
                "washer",
                "o_ring",
                "angle_bar",
                "custom_part",
                "assembled_item",
            ],
        )
        elec_fields = {f["name"]: f for f in schema["types"]["electronic_item"]["fields"]}
        self.assertIn("package_size", elec_fields)
        self.assertNotIn("size", elec_fields)

        screw_fields = {f["name"]: f for f in schema["types"]["screw"]["fields"]}
        self.assertEqual(
            [o["value"] for o in screw_fields["head_type"]["options"]],
            ["سرخزینه", "آلنی", "قارچی", "مغزی", "شش ضلعی"],
        )
        self.assertEqual(
            [o["value"] for o in screw_fields["drive_type"]["options"]],
            ["چهارسو", "آلنی"],
        )

        washer_fields = {f["name"]: f for f in schema["types"]["washer"]["fields"]}
        self.assertIn("inner_diameter", washer_fields)
        self.assertIn("outer_diameter", washer_fields)
        self.assertNotIn("diameter", washer_fields)

        angle_fields = {f["name"]: f for f in schema["types"]["angle_bar"]["fields"]}
        self.assertEqual(list(angle_fields.keys()), ["length", "width", "material"])
        self.assertEqual(
            [o["value"] for o in angle_fields["material"]["options"]],
            ["ALUMINUM", "IRON", "PLASTIC"],
        )

        # Download & verify all Excel templates
        for item_type in schema["order"]:
            tpl = self.client.get(f"/api/import/template/{item_type}")
            self.assertEqual(tpl.status_code, 200, f"Template failed for {item_type}")
            wb = load_workbook(BytesIO(tpl.data))
            self.assertIn("Field Guide", wb.sheetnames)
            headers = [c.value for c in wb.active[1]]
            if item_type == "electronic_item":
                self.assertIn("package_size", headers)
            elif item_type == "washer":
                self.assertNotIn("diameter", headers)
                self.assertIn("inner_diameter", headers)
                self.assertIn("outer_diameter", headers)
            elif item_type == "o_ring":
                self.assertNotIn("cross_section", headers)
                self.assertIn("inner_diameter", headers)
                self.assertIn("outer_diameter", headers)
            elif item_type == "angle_bar":
                self.assertIn("length", headers)
                self.assertIn("width", headers)
                self.assertIn("material", headers)

        # 1) Electronic import (9 valid rows + 1 invalid mounting 'SM', verifying custom column mapping)
        elec_wb_buf = _make_xlsx_bytes(
            ["part_code", "main_cat", "sub_category", "model", "footprint", "mounting_type", "voltage", "location", "quantity", "price"],
            [
                ["1001", "Electronic", "Resistor", "0.33R", "1206", "SM", None, "E1", 50, 2],      # invalid mounting_type 'SM'
                ["1002", "Electronic", "Resistor", "1.3R", "1206", "SMD", None, "E1", 90, 3],
                ["1003", "Electronic", "Resistor", "1.5K", "0805", "DIP", None, "E1", 60, 2],
                ["1004", "Electronic", "Capacitor", "100pF", "0603", "SMD", "50V", "E2", 20, 3],
                ["1005", "Electronic", "Capacitor", "10uF", "0805", "SMD", "25V", "E2", 40, 5],
                ["1006", "Electronic", "Diode", "1N4148", "SOD-123", "SMD", "75V", "E3", 100, 4],
                ["1007", "Electronic", "Relay", "SRD-05VDC", "THT", "DIP", "5V", "E4", 15, 12],
                ["1008", "Electronic", "Microcontroller", "STM32F4", "LQFP-64", "SMD", "3.3V", "E5", 10, 50],
                ["1009", "Electronic", "Resistor", "10K", "0603", "SMD", None, "E1", 120, 2],
                ["1010", "Electronic", "Capacitor", "100nF", "0603", "SMD", "50V", "E2", 200, 1],
            ],
        )
        elec_bytes = elec_wb_buf.getvalue()
        up = self.client.post(
            "/api/import/upload",
            data={"file": (BytesIO(elec_bytes), "electronic_batch.xlsx"), "item_type": "electronic_item"},
            content_type="multipart/form-data",
        )
        self.assertEqual(up.status_code, 200, up.get_data(as_text=True))
        up_json = up.get_json()
        self.assertEqual(up_json["total_data_rows"], 10)
        self.assertEqual(up_json["suggested_mapping"]["package_size"], "footprint")

        # Explicitly verify manual column assignment works for arbitrary column header names
        manual_mapping = dict(up_json["suggested_mapping"])
        manual_mapping["item_code"] = "part_code"
        manual_mapping["category"] = "main_cat"

        prev = self.client.post(
            "/api/import/preview",
            json={
                "upload_id": up_json["upload_id"],
                "item_type": "electronic_item",
                "sheet_name": up_json["selected_sheet"],
                "column_mapping": manual_mapping,
                "existing_policy": "skip",
            },
        ).get_json()
        self.assertEqual(prev["summary"]["valid_new_rows"], 9)
        self.assertEqual(prev["summary"]["invalid_rows"], 1)

        conf = self.client.post(
            "/api/import/confirm",
            json={
                "upload_id": up_json["upload_id"],
                "item_type": "electronic_item",
                "sheet_name": up_json["selected_sheet"],
                "column_mapping": manual_mapping,
                "existing_policy": "skip",
            },
        ).get_json()
        self.assertEqual(conf["summary"]["created_items"], 9)
        self.assertEqual(conf["summary"]["failed_rows"], 1)
        self.assertEqual(conf["summary"]["opening_transactions_created"], 9)

        item_1002 = self.client.get("/api/items?item_code=1002").get_json()["items"][0]
        self.assertEqual(item_1002["item_type"], "electronic_item")
        self.assertEqual(item_1002["quantity"], 90)
        self.assertAlmostEqual(item_1002["weighted_avg_cost"], 3.0)
        self.assertAlmostEqual(item_1002["last_purchase_cost"], 3.0)

        # Re-importing same file under 'skip' creates zero duplicates
        conf_skip = self._upload_and_import_type(
            "electronic_item",
            BytesIO(elec_bytes),
            "electronic_batch.xlsx",
            policy="skip",
            mapping_override={"item_code": "part_code", "category": "main_cat"},
        )
        self.assertEqual(conf_skip["summary"]["created_items"], 0)
        self.assertEqual(conf_skip["summary"]["skipped_items"], 9)

        # Re-importing under 'update_metadata' updates specs without touching stock
        conf_upd = self._upload_and_import_type(
            "electronic_item",
            BytesIO(elec_bytes),
            "electronic_batch.xlsx",
            policy="update_metadata",
            mapping_override={"item_code": "part_code", "category": "main_cat"},
        )
        self.assertEqual(conf_upd["summary"]["updated_items"], 9)
        self.assertEqual(conf_upd["summary"]["opening_transactions_created"], 0)

        # Custom Electronic edge cases: duplicate code, missing category, zero qty, nullable model + package_size
        edge_xlsx = _make_xlsx_bytes(
            ["item_code", "category", "sub_category", "model", "package_size", "location", "quantity", "price"],
            [
                ["DUP-1", "Electronics", "Diode", "1N4148", "DO-35", "A1", 10, 5000],
                ["DUP-1", "Electronics", "Diode", "1N4148", "DO-35", "A1", 20, 5000],
                ["NOCAT-1", "", "", "1N4007", "DO-41", "A2", 5, 1000],
                ["ZERO-1", "Electronics", "MCU", "STM32F103", "LQFP-48", "B1", 0, None],
                ["NOMODEL-IMP", "Electronics", "Diode", None, "0805", "A3", 5, 1000],
            ],
        )
        conf_edge = self._upload_and_import_type("electronic_item", edge_xlsx, "edge_elec.xlsx")
        self.assertEqual(conf_edge["summary"]["duplicate_rows"], 2)
        self.assertEqual(conf_edge["summary"]["invalid_or_missing_rows"], 1)
        self.assertEqual(conf_edge["summary"]["created_items"], 2)

        nomodel_imp = self.client.get("/api/items?item_code=NOMODEL-IMP").get_json()["items"][0]
        self.assertIsNone(nomodel_imp["specs"]["model"])
        self.assertEqual(nomodel_imp["specs"]["package_size"], "0805")
        self.assertEqual(nomodel_imp["quantity"], 5)

        zero_item = self.client.get("/api/items?item_code=ZERO-1").get_json()["items"][0]
        self.assertEqual(zero_item["quantity"], 0)
        self.assertIsNone(zero_item["weighted_avg_cost"])

        # 2) Screw import (valid Farsi head/drive + invalid M5 string rejected + Mechanical-in-Electronic blocked)
        screw_xlsx = _make_xlsx_bytes(
            ["item_code", "diameter", "length", "material", "head_type", "drive_type", "location", "quantity", "price"],
            [
                ["IMP-SCR-1", 4, 12, "STAINLESS_STEEL", "آلنی", "آلنی", "M1", 100, 15000],
                ["IMP-SCR-2", 3, 8, "BLACK", "قارچی", "چهارسو", "M1", 60, 12000],
                ["IMP-SCR-BAD", "M5", 10, "WHITE", "سرخزینه", "چهارسو", "M1", 10, 5000],
            ],
        )
        conf_scr = self._upload_and_import_type("screw", screw_xlsx, "screws.xlsx")
        self.assertEqual(conf_scr["summary"]["created_items"], 2)
        self.assertEqual(conf_scr["summary"]["failed_rows"], 1)
        scr1 = self.client.get("/api/items?item_code=IMP-SCR-1").get_json()["items"][0]
        self.assertEqual(scr1["item_type"], "screw")
        self.assertEqual(scr1["specs"]["head_type"], "آلنی")
        self.assertEqual(scr1["specs"]["drive_type"], "آلنی")
        self.assertAlmostEqual(float(scr1["specs"]["diameter"]), 4.0)

        # Cross-type update_metadata rejection: try updating existing screw IMP-SCR-1 via nut import
        wrong_type_xlsx = _make_xlsx_bytes(
            ["item_code", "diameter", "material", "location", "quantity", "price"],
            [["IMP-SCR-1", 4, "IRON", "M2", 10, 2000]],
        )
        conf_wrong = self._upload_and_import_type("nut", wrong_type_xlsx, "wrong_nut.xlsx", policy="update_metadata")
        self.assertEqual(conf_wrong["summary"]["updated_items"], 0)
        self.assertEqual(conf_wrong["summary"]["failed_rows"], 1)

        # 3) Nut, Spacer, Washer, and O-Ring imports (verify auto cross_section & outer<=inner rejection)
        nut_xlsx = _make_xlsx_bytes(
            ["item_code", "diameter", "material", "location", "quantity", "price"],
            [["IMP-NUT-1", 4, "IRON", "M2", 200, 5000]],
        )
        self.assertEqual(self._upload_and_import_type("nut", nut_xlsx, "nuts.xlsx")["summary"]["created_items"], 1)

        spacer_xlsx = _make_xlsx_bytes(
            ["item_code", "diameter", "length", "material", "spacer_type", "location", "quantity", "price"],
            [["IMP-SPC-1", 3, 15, "PLASTIC", "F", "M3", 80, 20000]],
        )
        self.assertEqual(self._upload_and_import_type("spacer", spacer_xlsx, "spacers.xlsx")["summary"]["created_items"], 1)

        washer_xlsx = _make_xlsx_bytes(
            ["item_code", "inner_diameter", "outer_diameter", "material", "washer_type", "location", "quantity", "price"],
            [
                ["IMP-WSH-1", 5, 10, "STAINLESS_STEEL", "SPRING", "M4", 150, 4000],
                ["IMP-WSH-BAD", 10, 5, "IRON", "PLAIN", "M4", 20, 2000],
            ],
        )
        conf_wsh_imp = self._upload_and_import_type("washer", washer_xlsx, "washers.xlsx")
        self.assertEqual(conf_wsh_imp["summary"]["created_items"], 1)
        self.assertEqual(conf_wsh_imp["summary"]["failed_rows"], 1)

        oring_xlsx = _make_xlsx_bytes(
            ["item_code", "inner_diameter", "outer_diameter", "material", "location", "quantity", "price"],
            [
                ["IMP-ORG-1", 10, 16, "VITON", "M5", 40, 35000],
                ["IMP-ORG-BAD", 12, 10, "NBR", "M5", 10, 10000],
            ],
        )
        conf_org = self._upload_and_import_type("o_ring", oring_xlsx, "orings.xlsx")
        self.assertEqual(conf_org["summary"]["created_items"], 1)
        self.assertEqual(conf_org["summary"]["failed_rows"], 1)

        org1 = self.client.get("/api/items?item_code=IMP-ORG-1").get_json()["items"][0]
        self.assertAlmostEqual(float(org1["specs"]["cross_section"]), 3.0)

    def test_04_multi_type_crud_triggers_and_filters(self):
        self.login_admin()
        cat_elec = self._get_category_by_path("Electronic > Microcontroller")["id"]
        cat_screw = self._get_category_by_path("Mechanical > Screw")["id"]
        cat_oring = self._get_category_by_path("Mechanical > O-Ring")["id"]
        cat_mech_parent = self._get_category_by_path("Mechanical")["id"]

        # Reject non-leaf parent category on item creation
        non_leaf_resp = self.client.post(
            "/api/items",
            json={"item_code": "NONLEAF-1", "category_id": cat_mech_parent, "location": "L1", "specs": {}},
        )
        self.assertEqual(non_leaf_resp.status_code, 400)

        # Create O-Ring via API; cross_section must be computed by PostgreSQL regardless of payload
        org_resp = self.client.post(
            "/api/items",
            json={
                "item_code": "API-ORG-1",
                "category_id": cat_oring,
                "location": "S-1",
                "specs": {
                    "inner_diameter": 8,
                    "outer_diameter": 12.5,
                    "cross_section": 999,
                    "material": "SILICONE",
                },
            },
        )
        self.assertEqual(org_resp.status_code, 201, org_resp.get_data(as_text=True))
        org_item = org_resp.get_json()["item"]
        self.assertEqual(org_item["item_type"], "o_ring")
        self.assertAlmostEqual(float(org_item["specs"]["cross_section"]), 2.25)

        # Create Screw with Farsi head/drive values
        scr_resp = self.client.post(
            "/api/items",
            json={
                "item_code": "API-SCR-1",
                "category_id": cat_screw,
                "location": "S-2",
                "specs": {
                    "diameter": 5,
                    "length": 14,
                    "material": "WHITE",
                    "head_type": "مغزی",
                    "drive_type": "آلنی",
                },
            },
        )
        self.assertEqual(scr_resp.status_code, 201)
        scr_item = scr_resp.get_json()["item"]

        # PostgreSQL triggers must block wrong-type spec insert & duplicate spec table row
        db = self.app.extensions["db"]
        with db.connection() as conn:
            with conn.cursor() as cur:
                with self.assertRaises(psycopg2.errors.RaiseException):
                    cur.execute(
                        "INSERT INTO nut (item_id, diameter, material) VALUES (%s, 5, 'IRON');",
                        (scr_item["id"],),
                    )
                conn.rollback()

                with self.assertRaises(psycopg2.errors.RaiseException):
                    cur.execute(
                        "UPDATE item SET category_id = %s WHERE id = %s;",
                        (cat_elec, scr_item["id"]),
                    )
                conn.rollback()

                cur.execute(
                    "INSERT INTO item (item_code, category_id, location) VALUES ('TRIG-RAW', %s, 'T1') RETURNING id;",
                    (cat_elec,),
                )
                raw_elec_id = cur.fetchone()[0]
                with self.assertRaises(psycopg2.errors.RaiseException):
                    cur.execute(
                        "INSERT INTO screw (item_id, diameter, length) VALUES (%s, 3, 10);",
                        (raw_elec_id,),
                    )
                conn.rollback()

        # Cannot add child category under a populated leaf category
        bad_sub = self.client.post(
            "/api/categories",
            json={"name": "SubUnderScrew", "parent_id": cat_screw},
        )
        self.assertEqual(bad_sub.status_code, 409)

        # Numeric mm range filter + Farsi head_type filter
        filtered_screw = self.client.get(
            "/api/items?item_type=screw&min_length=13&max_length=15&head_type=مغزی"
        ).get_json()
        self.assertEqual(filtered_screw["total"], 1)
        self.assertEqual(filtered_screw["items"][0]["item_code"], "API-SCR-1")

        # O-Ring computed cross_section filter
        filtered_org = self.client.get("/api/items?item_type=o_ring&cross_section=3").get_json()
        self.assertEqual(filtered_org["total"], 1)
        self.assertEqual(filtered_org["items"][0]["item_code"], "IMP-ORG-1")

        # Electronic package_size filter
        filtered_elec = self.client.get("/api/items?item_type=electronic_item&package_size=0805").get_json()
        self.assertGreaterEqual(filtered_elec["total"], 1)

    def test_05_transactions_mixed_cart_concurrency_and_immutability(self):
        self.login_admin()
        cat_res = self._get_category_by_path("Electronic > Resistor")["id"]

        item_resp = self.client.post(
            "/api/items",
            json={
                "item_code": "TEST-WAC-1",
                "category_id": cat_res,
                "location": "C4",
                "specs": {
                    "model": "ATmega328P",
                    "package_size": "TQFP-32",
                    "mounting_type": "SMD",
                },
            },
        )
        self.assertEqual(item_resp.status_code, 201)
        item = item_resp.get_json()["item"]
        item_id = item["id"]

        no_price = self.client.post(
            "/api/transactions",
            json={"item_id": item_id, "transaction_type": "PURCHASE_IN", "quantity": 10},
        )
        self.assertEqual(no_price.status_code, 400)

        p1 = self.client.post(
            "/api/transactions",
            json={"item_id": item_id, "transaction_type": "PURCHASE_IN", "quantity": 100, "price": "2.00"},
        )
        self.assertEqual(p1.status_code, 201)
        p2 = self.client.post(
            "/api/transactions",
            json={"item_id": item_id, "transaction_type": "PURCHASE_IN", "quantity": 50, "price": "5.00"},
        )
        self.assertEqual(p2.status_code, 201)
        p2_data = p2.get_json()
        self.assertEqual(p2_data["inventory"]["current_quantity"], 150)
        self.assertAlmostEqual(p2_data["inventory"]["weighted_avg_cost"], 3.0)
        self.assertAlmostEqual(p2_data["inventory"]["last_purchase_cost"], 5.0)

        out_with_price = self.client.post(
            "/api/transactions",
            json={"item_id": item_id, "transaction_type": "OUT", "quantity": 10, "price": 1.0},
        )
        self.assertEqual(out_with_price.status_code, 400)

        out_ok = self.client.post(
            "/api/transactions",
            json={"item_id": item_id, "transaction_type": "OUT", "quantity": 30},
        )
        self.assertEqual(out_ok.status_code, 201)
        out_data = out_ok.get_json()
        self.assertEqual(out_data["transaction"]["stock_before"], 150)
        self.assertEqual(out_data["transaction"]["stock_after"], 120)
        self.assertAlmostEqual(out_data["transaction"]["unit_cost_snapshot"], 3.0)
        self.assertAlmostEqual(out_data["transaction"]["transaction_cost_snapshot"], 90.0)

        # SCRAP_OUT with explicit price must fail
        scrap_with_price = self.client.post(
            "/api/transactions",
            json={"item_id": item_id, "transaction_type": "SCRAP_OUT", "quantity": 5, "price": 1.0},
        )
        self.assertEqual(scrap_with_price.status_code, 400)

        # Valid SCRAP_OUT 5 -> stock 115, preserves WAC=3.0 & LPC=5.0, records snapshot cost 15.0
        scrap_ok = self.client.post(
            "/api/transactions",
            json={
                "item_id": item_id,
                "transaction_type": "SCRAP_OUT",
                "quantity": 5,
                "description": "خرابی هنگام مونتاژ",
            },
        )
        self.assertEqual(scrap_ok.status_code, 201, scrap_ok.get_data(as_text=True))
        scrap_data = scrap_ok.get_json()
        self.assertEqual(scrap_data["transaction"]["transaction_type"], "SCRAP_OUT")
        self.assertEqual(scrap_data["transaction"]["stock_before"], 120)
        self.assertEqual(scrap_data["transaction"]["stock_after"], 115)
        self.assertAlmostEqual(scrap_data["transaction"]["unit_cost_snapshot"], 3.0)
        self.assertAlmostEqual(scrap_data["transaction"]["transaction_cost_snapshot"], 15.0)
        self.assertAlmostEqual(scrap_data["inventory"]["weighted_avg_cost"], 3.0)
        self.assertAlmostEqual(scrap_data["inventory"]["last_purchase_cost"], 5.0)

        adj_out = self.client.post(
            "/api/transactions",
            json={"item_id": item_id, "transaction_type": "ADJUSTMENT_OUT", "quantity": 95},
        )
        self.assertEqual(adj_out.status_code, 201)
        self.assertEqual(adj_out.get_json()["inventory"]["current_quantity"], 20)

        # Mixed Electronic + Mechanical bulk cart with duplicate rows exceeding stock for TEST-WAC-1
        mech_item = self.client.get("/api/items?item_code=IMP-SCR-1").get_json()["items"][0]
        elec_other = self.client.get("/api/items?item_code=1003").get_json()["items"][0]
        bulk = self.client.post(
            "/api/transactions/bulk",
            json={
                "transaction_type": "OUT",
                "items": [
                    {"item_id": item_id, "quantity": 15},
                    {"item_id": item_id, "quantity": 15},
                    {"item_id": elec_other["id"], "quantity": 5},
                    {"item_id": mech_item["id"], "quantity": 10},
                ],
            },
        )
        self.assertEqual(bulk.status_code, 200)
        bulk_json = bulk.get_json()
        self.assertEqual(bulk_json["summary"]["succeeded"], 2)
        self.assertEqual(bulk_json["summary"]["failed"], 1)

        by_id = {r["item_id"]: r for r in bulk_json["results"]}
        self.assertEqual(by_id[item_id]["status"], "failed")
        self.assertEqual(by_id[item_id]["requested_quantity"], 30)
        self.assertEqual(by_id[mech_item["id"]]["status"], "succeeded")
        self.assertEqual(by_id[mech_item["id"]]["item_type"], "screw")
        self.assertEqual(by_id[mech_item["id"]]["category_name"], "Mechanical")
        self.assertEqual(by_id[mech_item["id"]]["subcategory_name"], "Screw")

        def attempt_withdraw(_idx):
            with self.app.test_client() as tc:
                tc.post("/api/auth/login", json={"user_name": "admin", "password": "Admin@1234"})
                return tc.post(
                    "/api/transactions",
                    json={"item_id": item_id, "transaction_type": "OUT", "quantity": 6},
                ).status_code

        with ThreadPoolExecutor(max_workers=10) as pool:
            statuses = list(pool.map(attempt_withdraw, range(10)))

        self.assertEqual(statuses.count(201), 3)
        self.assertEqual(statuses.count(400), 7)

        detail = self.client.get(f"/api/items/{item_id}").get_json()["item"]
        self.assertEqual(detail["quantity"], 2)

        db = self.app.extensions["db"]
        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM inventory_transaction LIMIT 1;")
                tx_id = cur.fetchone()[0]
                with self.assertRaises(psycopg2.errors.RaiseException):
                    cur.execute("UPDATE inventory_transaction SET quantity = 999 WHERE id = %s;", (tx_id,))
                conn.rollback()
                with self.assertRaises(psycopg2.errors.RaiseException):
                    cur.execute("DELETE FROM inventory_transaction WHERE id = %s;", (tx_id,))
                conn.rollback()

    def test_06_bom_calculator_mixed_read_only_and_incomplete_cost(self):
        self.login_admin()
        cat_res = self._get_category_by_path("Electronic > Resistor")["id"]

        unpriced = self.client.post(
            "/api/items",
            json={
                "item_code": "UNPRICED-1",
                "category_id": cat_res,
                "location": "Z9",
                "specs": {"model": "Mystery Header"},
            },
        ).get_json()["item"]
        self.client.post(
            "/api/transactions",
            json={"item_id": unpriced["id"], "transaction_type": "ADJUSTMENT_IN", "quantity": 50},
        )

        db = self.app.extensions["db"]
        with db.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM inventory_transaction;")
            tx_count_before = cur.fetchone()["c"]

        # Mixed Electronic + Mechanical BOM (1002 price 3 + IMP-ORG-1 price 35000 + 1004 price 3)
        bom_complete_xlsx = _make_xlsx_bytes(
            ["Item Code", "Quantity", "Item Name"],
            [
                ["1002", 5, "Res 1.3"],
                ["1002", 5, "Res 1.3"],       # merged => 10 * 3 = 30
                ["1004", 25, "Cap 100pF"],    # Insufficient (20), cost = 75
                ["IMP-ORG-1", 2, "O-Ring"],   # Mechanical available => 2 * 35000 = 70000
            ],
        )
        calc1 = self.client.post(
            "/api/bom/calculate",
            data={"file": (bom_complete_xlsx, "bom_ok.xlsx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(calc1.status_code, 200)
        j1 = calc1.get_json()
        self.assertTrue(j1["read_only"])
        self.assertEqual(j1["availability_summary"]["available"], 2)
        self.assertEqual(j1["availability_summary"]["insufficient"], 1)
        self.assertEqual(j1["availability_summary"]["merged_duplicate_rows"], 1)
        self.assertTrue(j1["cost_summary"]["wac_complete"])
        self.assertAlmostEqual(j1["cost_summary"]["wac_total"], 70105.0)

        exp_bom = self.client.post("/api/bom/export", json={"upload_id": j1["upload_id"]})
        self.assertEqual(exp_bom.status_code, 200)
        wb_bom = load_workbook(BytesIO(exp_bom.data))
        self.assertIn("BOM Cost Summary", wb_bom.sheetnames)
        self.assertIn("Inventory Availability", wb_bom.sheetnames)
        bom_cost_headers = [c.value for c in wb_bom["BOM Cost Summary"][1]]
        self.assertIn("Weighted Avg Unit Cost (Rial)", bom_cost_headers)
        self.assertFalse(any("Toman" in str(h) for h in bom_cost_headers))
        avail_headers = [c.value for c in wb_bom["Inventory Availability"][1]]
        self.assertIn("Item Type", avail_headers)
        self.assertIn("Specifications", avail_headers)

        bom_mixed_xlsx = _make_xlsx_bytes(
            ["Item Code", "Quantity"],
            [
                ["1002", 2],
                ["ZERO-1", 3],
                ["UNPRICED-1", 4],
                ["NO-SUCH-PART", 1],
                ["BAD-QTY", -5],
            ],
        )
        calc2 = self.client.post(
            "/api/bom/calculate",
            data={"file": (bom_mixed_xlsx, "bom_mixed.xlsx")},
            content_type="multipart/form-data",
        ).get_json()
        self.assertEqual(calc2["availability_summary"]["out_of_stock"], 1)
        self.assertEqual(calc2["availability_summary"]["unknown"], 1)
        self.assertEqual(calc2["availability_summary"]["invalid_rows"], 1)
        self.assertFalse(calc2["cost_summary"]["wac_complete"])
        self.assertIsNone(calc2["cost_summary"]["wac_total"])
        self.assertAlmostEqual(calc2["cost_summary"]["wac_known_subtotal"], 6.0)

        with db.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM inventory_transaction;")
            tx_count_after = cur.fetchone()["c"]
        self.assertEqual(tx_count_before, tx_count_after)

    def test_07_exports_dashboard_analytics_and_pages(self):
        self.login_admin()

        dash = self.client.get("/api/dashboard/summary").get_json()
        m = dash["metrics"]
        self.assertNotIn("low_stock", m)
        self.assertNotIn("low_stock_count", m)
        self.assertFalse(m["wac_complete"])
        self.assertGreaterEqual(m["wac_missing_cost_items"], 1)
        self.assertGreaterEqual(m["zero_stock_count"], 1)
        self.assertEqual(len(dash["recent_movements"]), 5)
        self.assertEqual(len(dash["recent_items"]), 5)
        self.assertIn("item_type", dash["recent_items"][0])

        analytics = self.client.get("/api/reports/analytics")
        self.assertEqual(analytics.status_code, 200)

        # Single-type inventory export (Screws only -> 1 worksheet with Screw headers)
        exp_screw = self.client.get("/api/export/inventory?item_type=screw")
        self.assertEqual(exp_screw.status_code, 200)
        wb_scr = load_workbook(BytesIO(exp_screw.data))
        self.assertEqual(len(wb_scr.sheetnames), 1)
        scr_headers = [c.value for c in wb_scr.active[1]]
        self.assertIn("Diameter (mm)", scr_headers)
        self.assertIn("Head Type", scr_headers)

        # Multi-type inventory export -> multiple worksheets per present component type
        exp_all = self.client.get("/api/export/inventory")
        self.assertEqual(exp_all.status_code, 200)
        self.assertRegex(exp_all.headers["Content-Disposition"], r"inventory_report_\d{8}_\d{4}\.xlsx")
        wb_all = load_workbook(BytesIO(exp_all.data))
        self.assertGreaterEqual(len(wb_all.sheetnames), 6)
        self.assertIn("Electronic Items", wb_all.sheetnames)
        self.assertIn("O-Rings", wb_all.sheetnames)
        oring_headers = [c.value for c in wb_all["O-Rings"][1]]
        self.assertIn("Cross Section (mm)", oring_headers)
        elec_headers = [c.value for c in wb_all["Electronic Items"][1]]
        self.assertIn("Package Size", elec_headers)
        self.assertIn("Weighted Avg Cost (Rial)", elec_headers)
        self.assertIn("Total Value (WAC) (Rial)", elec_headers)
        self.assertFalse(any("Toman" in str(h) for h in elec_headers))
        self.assertIn("Updated At (Jalali)", elec_headers)

        # Transaction Excel export (OPENING + SCRAP_OUT filter)
        exp_tx = self.client.get("/api/export/transactions?transaction_type=OPENING")
        self.assertEqual(exp_tx.status_code, 200)
        wb_tx = load_workbook(BytesIO(exp_tx.data))
        tx_headers = [c.value for c in wb_tx.active[1]]
        self.assertIn("Item Type", tx_headers)
        self.assertIn("Specifications", tx_headers)
        self.assertIn("Entered Price (Rial)", tx_headers)
        self.assertFalse(any("Toman" in str(h) for h in tx_headers))
        self.assertIn("Timestamp (Jalali)", tx_headers)
        self.assertNotIn("Timestamp (UTC)", tx_headers)
        self.assertRegex(str(wb_tx.active.cell(row=2, column=2).value), r"^\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}$")
        tx_qty_col = tx_headers.index("Quantity") + 1
        tx_type_col = tx_headers.index("Type") + 1
        self.assertEqual(wb_tx.active.cell(row=2, column=tx_type_col).value, "موجودی اولیه")
        self.assertGreater(wb_tx.active.cell(row=2, column=tx_qty_col).value, 0)
        self.assertEqual(wb_tx.active.cell(row=2, column=tx_qty_col).number_format, "+#,##0;-#,##0;0")

        exp_scrap = self.client.get("/api/export/transactions?transaction_type=SCRAP_OUT")
        self.assertEqual(exp_scrap.status_code, 200)
        wb_scrap = load_workbook(BytesIO(exp_scrap.data))
        ws_scrap = wb_scrap.active
        self.assertGreaterEqual(ws_scrap.max_row, 2)
        scrap_headers = [c.value for c in ws_scrap[1]]
        type_col_idx = scrap_headers.index("Type") + 1
        scrap_qty_col = scrap_headers.index("Quantity") + 1
        scrap_types = [ws_scrap.cell(row=r, column=type_col_idx).value for r in range(2, ws_scrap.max_row + 1)]
        scrap_qtys = [ws_scrap.cell(row=r, column=scrap_qty_col).value for r in range(2, ws_scrap.max_row + 1)]
        self.assertTrue(all(t == "خروج ضایعات" for t in scrap_types))
        self.assertTrue(all(q < 0 for q in scrap_qtys))
        self.assertEqual(ws_scrap.cell(row=2, column=scrap_qty_col).number_format, "+#,##0;-#,##0;0")

        # All UI routes load cleanly with HTTP 200 for admin
        for route in ("/", "/inventory", "/transactions/new", "/bom", "/transactions", "/reports", "/excel", "/users", "/settings"):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200, f"Route {route} returned {resp.status_code}")

        inv_html = self.client.get("/inventory").get_data(as_text=True)
        for token in ("f-item-type", "inv-spec-filters", "inv-more-filters-btn", "قیمت میانگین", "<th>دسته‌بندی</th>", "<th>نوع</th>"):
            self.assertIn(token, inv_html)
        self.assertLess(inv_html.index("<th>دسته‌بندی</th>"), inv_html.index("<th>نوع</th>"))

        new_tx_html = self.client.get("/transactions/new").get_data(as_text=True)
        for token in (
            "tx-btn-new-item",
            "tx-btn-new-category",
            "tx-more-filters-btn",
            "tx-spec-filters",
            "tx-catalog-scroll",
            "tx-match-count",
            "t-item-type",
            "SCRAP_OUT",
            "خروج ضایعات",
        ):
            self.assertIn(token, new_tx_html)
        for removed in ("t-desc", "t-min-qty", "t-max-qty", "tx-catalog-pagination"):
            self.assertNotIn(removed, new_tx_html)

        tx_hist_html = self.client.get("/transactions").get_data(as_text=True)
        self.assertIn('value="SCRAP_OUT"', tx_hist_html)
        self.assertIn("خروج ضایعات", tx_hist_html)
        self.assertIn("PURCHASE_IN,OUT,ADJUSTMENT_IN,ADJUSTMENT_OUT,SCRAP_OUT", tx_hist_html)
        self.assertLess(tx_hist_html.index("<th>دسته‌بندی</th>"), tx_hist_html.index("<th>نوع</th>"))

        reports_html = self.client.get("/reports").get_data(as_text=True)
        for token in ("ex-item-type", "ex-spec-filters", "ex-preview-tbody", "scroll-table-8", "<th>دسته‌بندی</th>", "<th>نوع</th>"):
            self.assertIn(token, reports_html)
        self.assertLess(reports_html.index("<th>دسته‌بندی</th>"), reports_html.index("<th>نوع</th>"))

        bom_html = self.client.get("/bom").get_data(as_text=True)
        self.assertIn("<th>دسته‌بندی</th>", bom_html)
        self.assertIn("<th>نوع</th>", bom_html)
        self.assertLess(bom_html.index("<th>دسته‌بندی</th>"), bom_html.index("<th>نوع</th>"))

        excel_html = self.client.get("/excel").get_data(as_text=True)
        self.assertIn("imp-cards-grid", excel_html)
        excel_js = self.client.get("/static/js/pages/excel.js").get_data(as_text=True)
        self.assertIn("/api/import/template/", excel_js)

        repo_root = Path(__file__).resolve().parent.parent / "ims"
        for ui_file in (*repo_root.joinpath("templates").rglob("*.html"), *repo_root.joinpath("static").rglob("*.js")):
            text = ui_file.read_text(encoding="utf-8")
            self.assertNotIn("میانگین موزون", text, f"Found deprecated term in {ui_file}")
            self.assertNotIn("میانگین موزود", text, f"Found deprecated term in {ui_file}")

        self.assertIn("badge-stock-accent", (repo_root / "static" / "css" / "components.css").read_text(encoding="utf-8"))
        self.assertIn("badge-stock-accent", (repo_root / "static" / "js" / "ui.js").read_text(encoding="utf-8"))
        self.assertIn("bidi-ltr", (repo_root / "static" / "css" / "base.css").read_text(encoding="utf-8"))
        self.assertIn("formatSpecTextHtml", (repo_root / "static" / "js" / "spec_ui.js").read_text(encoding="utf-8"))
        self.assertIn("formatSpecTextHtml", (repo_root / "static" / "js" / "pages" / "new_transaction.js").read_text(encoding="utf-8"))
        for js_rel in ("ui.js", "pages/dashboard.js", "pages/transactions.js", "pages/new_transaction.js"):
            self.assertIn("fmtSignedTxQtyHtml", (repo_root / "static" / "js" / js_rel).read_text(encoding="utf-8"))

    def test_08_employee_rbac_restrictions(self):
        with self.app.test_client() as emp:
            login_r = emp.post("/api/auth/login", json={"user_name": "sara", "password": "newpass456"})
            self.assertEqual(login_r.status_code, 200)
            self.assertFalse(login_r.get_json()["user"]["is_admin"])

            self.assertEqual(emp.get("/excel").status_code, 403)
            self.assertEqual(emp.get("/api/import/template/screw").status_code, 403)
            self.assertEqual(emp.post("/api/import/upload").status_code, 403)
            self.assertEqual(emp.post("/api/import/inspect", json={}).status_code, 403)
            self.assertEqual(emp.post("/api/import/preview", json={}).status_code, 403)
            self.assertEqual(emp.post("/api/import/confirm", json={}).status_code, 403)

            self.assertEqual(emp.get("/users").status_code, 403)
            self.assertEqual(emp.get("/settings").status_code, 200)

            dash_html = emp.get("/").get_data(as_text=True)
            self.assertNotIn('href="/excel"', dash_html)
            self.assertNotIn('href="/users"', dash_html)
            self.assertIn('href="/settings"', dash_html)
            self.assertEqual(emp.get("/reports").status_code, 200)
            self.assertEqual(emp.get("/api/export/inventory").status_code, 403)
            self.assertEqual(emp.get("/api/export/transactions").status_code, 403)
            self.assertEqual(emp.post("/api/bom/export", json={}).status_code, 403)
            self.assertEqual(emp.get("/api/items/assembly-bom-template").status_code, 403)
            self.assertEqual(emp.get("/api/users").status_code, 403)
            self.assertEqual(emp.get("/api/items/spec-schema").status_code, 200)

            emp_tx_html = emp.get("/transactions").get_data(as_text=True)
            self.assertNotIn("h-dl-all-btn", emp_tx_html)
            self.assertNotIn("tx-export-btn", emp_tx_html)
            emp_rep_html = emp.get("/reports").get_data(as_text=True)
            self.assertNotIn("r-dl-inv", emp_rep_html)
            self.assertNotIn("ex-inv-dl-btn", emp_rep_html)

            elec_id = self._get_category_by_path("Electronic")["id"]
            cat_add = emp.post("/api/categories", json={"name": "EmpCreatedSub", "parent_id": elec_id})
            self.assertEqual(cat_add.status_code, 201)
            cat_id = cat_add.get_json()["category"]["id"]
            self.assertEqual(emp.put(f"/api/categories/{cat_id}", json={"name": "Edited"}).status_code, 403)
            self.assertEqual(emp.delete(f"/api/categories/{cat_id}").status_code, 403)

            roles = emp.get("/api/roles").get_json()["roles"]
            for role in roles:
                bad_user = emp.post(
                    "/api/users",
                    json={
                        "first_name": "X",
                        "last_name": "Y",
                        "user_name": f"escalate_{role['id']}",
                        "password": "123",
                        "role_id": role["id"],
                    },
                )
                self.assertEqual(bad_user.status_code, 403)

        self.login_admin()
        self.assertEqual(self.client.delete(f"/api/categories/{cat_id}").status_code, 200)

    def test_09_jalali_calendar_and_multi_table_schema(self):
        self.login_admin()

        db = self.app.extensions["db"]
        with db.cursor() as cur:
            cur.execute(
                """
                SELECT table_name, column_name, is_nullable, is_generated
                  FROM information_schema.columns
                 WHERE table_schema = 'public';
                """
            )
            cols = {(r["table_name"], r["column_name"]): r for r in cur.fetchall()}

        self.assertEqual(cols[("app_user", "role_id")]["is_nullable"], "NO")
        self.assertEqual(cols[("electronic_item", "model")]["is_nullable"], "YES")
        self.assertIn(("electronic_item", "package_size"), cols)
        self.assertNotIn(("item", "model"), cols)
        self.assertEqual(cols[("o_ring", "cross_section")]["is_generated"], "ALWAYS")
        self.assertEqual(cols[("inventory_transaction", "created_at_jalali")]["is_nullable"], "NO")
        self.assertIn(("washer", "inner_diameter"), cols)
        self.assertIn(("washer", "outer_diameter"), cols)
        self.assertNotIn(("washer", "diameter"), cols)
        self.assertIn(("angle_bar", "length"), cols)
        self.assertIn(("angle_bar", "width"), cols)
        self.assertIn(("angle_bar", "material"), cols)

        for tbl in ("electronic_item", "spacer", "screw", "nut", "washer", "o_ring", "angle_bar"):
            self.assertTrue(any(t == tbl for t, _ in cols))

        self.assertEqual(gregorian_to_jalali(2025, 3, 20), (1403, 12, 30))
        self.assertEqual(jalali_to_gregorian(1403, 12, 30), (2025, 3, 20))
        self.assertEqual(gregorian_to_jalali(2026, 11, 23), (1405, 9, 2))

        sample_instants = (
            datetime(2025, 3, 19, 20, 30, 0, tzinfo=timezone.utc),
            datetime(2025, 3, 20, 20, 30, 0, tzinfo=timezone.utc),
            datetime(2026, 11, 23, 8, 45, 12, tzinfo=timezone.utc),
        )
        with db.cursor() as cur:
            for dt in sample_instants:
                cur.execute("SELECT fn_to_jalali_timestamp(%s::timestamptz) AS jts;", (dt,))
                self.assertEqual(cur.fetchone()["jts"], format_jalali_datetime(dt))

        cat_diode = self._get_category_by_path("Electronic > Diode")["id"]
        no_model_resp = self.client.post(
            "/api/items",
            json={
                "item_code": "NOMODEL-API",
                "category_id": cat_diode,
                "location": "D4",
                "specs": {"model": ""},
            },
        )
        self.assertEqual(no_model_resp.status_code, 201)
        no_model_item = no_model_resp.get_json()["item"]
        self.assertIsNone(no_model_item["specs"]["model"])

        tx_resp = self.client.post(
            "/api/transactions",
            json={
                "item_id": no_model_item["id"],
                "transaction_type": "OPENING",
                "quantity": 12,
                "price": "25000",
            },
        )
        self.assertEqual(tx_resp.status_code, 201)
        tx = tx_resp.get_json()["transaction"]
        self.assertRegex(tx["created_at_jalali"], r"^\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}$")

        today_j = format_jalali_date()
        res_today = self.client.get(f"/api/transactions?date_from={today_j}&date_to={today_j}")
        self.assertEqual(res_today.status_code, 200)
        self.assertGreaterEqual(res_today.get_json()["total"], 10)

        res_old = self.client.get("/api/transactions?date_from=1390/01/01&date_to=1390/01/02")
        self.assertEqual(res_old.status_code, 200)
        self.assertEqual(res_old.get_json()["total"], 0)

        res_invalid_date = self.client.get("/api/transactions?date_from=1405/12/30")
        self.assertEqual(res_invalid_date.status_code, 400)

        bom_null = _make_xlsx_bytes(["Item Code", "Quantity"], [["NOMODEL-API", 3]])
        bom_resp = self.client.post(
            "/api/bom/calculate",
            data={"file": (bom_null, "bom_nomodel.xlsx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(bom_resp.status_code, 200)
        self.assertEqual(bom_resp.get_json()["availability_summary"]["available"], 1)

        non_open_resp = self.client.get(
            "/api/transactions?transaction_type=PURCHASE_IN,OUT,ADJUSTMENT_IN,ADJUSTMENT_OUT,SCRAP_OUT"
        )
        self.assertEqual(non_open_resp.status_code, 200)
        non_open_data = non_open_resp.get_json()
        self.assertGreaterEqual(non_open_data["total"], 1)
        self.assertTrue(all(t["transaction_type"] != "OPENING" for t in non_open_data["transactions"]))

        scrap_filter_resp = self.client.get("/api/transactions?transaction_type=SCRAP_OUT")
        self.assertEqual(scrap_filter_resp.status_code, 200)
        scrap_filter_data = scrap_filter_resp.get_json()
        self.assertGreaterEqual(scrap_filter_data["total"], 1)
        self.assertTrue(all(t["transaction_type"] == "SCRAP_OUT" for t in scrap_filter_data["transactions"]))

    def test_10_multilingual_excel_categories_and_category_spec_type(self):
        self.login_admin()

        # 1) Import Screws using Persian ("مکانیک" > "پیچ"), mixed ("Mechanical" > "پیچ آلنی"),
        # and lowercase English ("mechanical" > "screw" reusing seeded Mechanical > Screw).
        fa_screw_xlsx = _make_xlsx_bytes(
            ["کد قطعه", "دسته بندی", "زیر دسته", "diameter", "length", "material", "head_type", "drive_type", "محل نگهداری", "تعداد", "قیمت"],
            [
                ["FA-SCR-1", "مکانیک", "پیچ", 4, 12, "استیل ضدزنگ", "آلنی", "آلنی", "P-1", 50, 15000],
                ["MIX-SCR-1", "Mechanical", "پیچ آلنی", 3, 10, "مشکی", "آلنی", "آلنی", "P-2", 40, 10000],
                ["EN-SCR-1", "mechanical", "screw", 5, 20, "سفید", "قارچی", "چهارسو", "P-3", 30, 18000],
            ],
        )
        conf_scr = self._upload_and_import_type("screw", fa_screw_xlsx, "fa_screws.xlsx")
        self.assertEqual(conf_scr["summary"]["created_items"], 3, conf_scr)
        self.assertEqual(conf_scr["summary"]["failed_rows"], 0)

        fa_scr_item = self.client.get("/api/items?item_code=FA-SCR-1").get_json()["items"][0]
        self.assertEqual(fa_scr_item["category_path"], "مکانیک > پیچ")
        self.assertEqual(fa_scr_item["item_type"], "screw")
        self.assertEqual(fa_scr_item["specs"]["material"], "STAINLESS_STEEL")

        mix_scr_item = self.client.get("/api/items?item_code=MIX-SCR-1").get_json()["items"][0]
        self.assertEqual(mix_scr_item["category_path"], "Mechanical > پیچ آلنی")
        self.assertEqual(mix_scr_item["item_type"], "screw")
        self.assertEqual(mix_scr_item["specs"]["material"], "BLACK")

        # 2) Import Washers using Persian ("مکانیک" > "واشر") and Persian headers/enum values
        fa_washer_xlsx = _make_xlsx_bytes(
            ["item_code", "category", "sub_category", "قطر داخلی", "قطر خارجی", "washer_type", "material", "location", "quantity", "price"],
            [["FA-WSH-1", "مکانیک", "واشر", 5, 12, "فنری", "استیل", "P-4", 120, 4500]],
        )
        conf_wsh = self._upload_and_import_type("washer", fa_washer_xlsx, "fa_washers.xlsx")
        self.assertEqual(conf_wsh["summary"]["created_items"], 1, conf_wsh)
        wsh_item = self.client.get("/api/items?item_code=FA-WSH-1").get_json()["items"][0]
        self.assertEqual(wsh_item["category_path"], "مکانیک > واشر")
        self.assertAlmostEqual(float(wsh_item["specs"]["inner_diameter"]), 5.0)
        self.assertAlmostEqual(float(wsh_item["specs"]["outer_diameter"]), 12.0)
        self.assertEqual(wsh_item["specs"]["washer_type"], "SPRING")
        self.assertEqual(wsh_item["specs"]["material"], "STAINLESS_STEEL")

        # 3) Import Electronic items using Persian ("قطعات الکترونیکی" > "مقاومت")
        fa_elec_xlsx = _make_xlsx_bytes(
            ["item_code", "category", "sub_category", "model", "package_size", "mounting_type", "location", "quantity", "price"],
            [["FA-RES-1", "قطعات الکترونیکی", "مقاومت", "10K 1%", "0603", "SMD", "E-FA", 200, 1200]],
        )
        conf_elec = self._upload_and_import_type("electronic_item", fa_elec_xlsx, "fa_elec.xlsx")
        self.assertEqual(conf_elec["summary"]["created_items"], 1, conf_elec)
        res_item = self.client.get("/api/items?item_code=FA-RES-1").get_json()["items"][0]
        self.assertEqual(res_item["category_path"], "قطعات الکترونیکی > مقاومت")
        self.assertEqual(res_item["item_type"], "electronic_item")

        # 4) Reject reusing existing "مکانیک > پیچ" (spec_type='screw') inside a Nut Excel import & SQL insert
        conflict_nut_xlsx = _make_xlsx_bytes(
            ["item_code", "category", "sub_category", "diameter", "material", "location", "quantity", "price"],
            [["CONFLICT-NUT-1", "مکانیک", "پیچ", 4, "IRON", "P-5", 10, 5000]],
        )
        up_conflict = self.client.post(
            "/api/import/upload",
            data={"file": (conflict_nut_xlsx, "conflict_nut.xlsx"), "item_type": "nut"},
            content_type="multipart/form-data",
        ).get_json()
        prev_conflict = self.client.post(
            "/api/import/preview",
            json={
                "upload_id": up_conflict["upload_id"],
                "item_type": "nut",
                "sheet_name": up_conflict["selected_sheet"],
                "column_mapping": up_conflict["suggested_mapping"],
            },
        ).get_json()
        self.assertEqual(prev_conflict["summary"]["invalid_rows"], 1)
        self.assertIn("already assigned to 'screw'", prev_conflict["rows"][0]["errors"][0])

        db = self.app.extensions["db"]
        with db.connection() as conn:
            with conn.cursor() as cur:
                with self.assertRaises(psycopg2.errors.RaiseException):
                    cur.execute(
                        "INSERT INTO nut (item_id, diameter, material) VALUES (%s, 4, 'IRON');",
                        (fa_scr_item["id"],),
                    )
                conn.rollback()

        # 5) Manual category creation with explicit Persian name + spec_type, safe rename of populated category,
        # and blocking spec_type change on populated category.
        custom_root = self.client.post("/api/categories", json={"name": "تجهیزات دستی"}).get_json()["category"]
        custom_leaf_resp = self.client.post(
            "/api/categories",
            json={"name": "اورینگ سیلیکونی", "parent_id": custom_root["id"], "spec_type": "o_ring"},
        )
        self.assertEqual(custom_leaf_resp.status_code, 201)
        custom_leaf = custom_leaf_resp.get_json()["category"]
        self.assertEqual(custom_leaf["spec_type"], "o_ring")

        custom_org = self.client.post(
            "/api/items",
            json={
                "item_code": "FA-ORG-MANUAL",
                "category_id": custom_leaf["id"],
                "location": "P-6",
                "specs": {"inner_diameter": 6, "outer_diameter": 10, "material": "سیلیکون"},
            },
        )
        self.assertEqual(custom_org.status_code, 201)
        self.assertAlmostEqual(float(custom_org.get_json()["item"]["specs"]["cross_section"]), 2.0)

        # Renaming populated leaf while keeping spec_type succeeds
        rename_ok = self.client.put(
            f"/api/categories/{custom_leaf['id']}",
            json={"name": "اورینگ نسوز", "parent_id": custom_root["id"], "spec_type": "o_ring"},
        )
        self.assertEqual(rename_ok.status_code, 200)
        self.assertEqual(rename_ok.get_json()["category"]["name"], "اورینگ نسوز")

        # Changing spec_type of populated leaf is rejected
        change_spec_bad = self.client.put(
            f"/api/categories/{custom_leaf['id']}",
            json={"name": "اورینگ نسوز", "parent_id": custom_root["id"], "spec_type": "nut"},
        )
        self.assertEqual(change_spec_bad.status_code, 409)

    def test_11_historical_inventory_as_of_date(self):
        self.login_admin()
        cat_res = self._get_category_by_path("Electronic > Resistor")["id"]
        db = self.app.extensions["db"]

        from datetime import timedelta
        d1_ts = parse_filter_date_to_tehran_range("1405/01/10")[0] + timedelta(hours=10)
        d2_ts = parse_filter_date_to_tehran_range("1405/02/15")[0] + timedelta(hours=14)
        d3_ts = parse_filter_date_to_tehran_range("1405/03/20")[0] + timedelta(hours=12)
        d4_ts = parse_filter_date_to_tehran_range("1405/03/25")[0] + timedelta(hours=11)

        with db.transaction() as cur:
            cur.execute("SELECT id FROM app_user WHERE user_name = 'admin';")
            admin_id = cur.fetchone()["id"]

            # Create HIST-ITEM-1 on 1405/01/10 with OPENING 100 @ 1000, then PURCHASE_IN 100 @ 2000 on 1405/02/15,
            # then OUT 50 + SCRAP_OUT 10 on 1405/03/20.
            cur.execute(
                """
                INSERT INTO item (item_code, category_id, location, created_at)
                VALUES ('HIST-ITEM-1', %s, 'H1', %s)
                RETURNING id;
                """,
                (cat_res, d1_ts),
            )
            item1_id = cur.fetchone()["id"]
            cur.execute(
                "INSERT INTO electronic_item (item_id, model, package_size) VALUES (%s, '10k', '0603');",
                (item1_id,),
            )

            cur.execute(
                """
                INSERT INTO inventory_transaction (user_id, item_id, quantity, transaction_type, price, created_at)
                VALUES (%s, %s, 100, 'OPENING', 1000, %s);
                """,
                (admin_id, item1_id, d1_ts),
            )
            cur.execute(
                """
                INSERT INTO inventory_transaction (user_id, item_id, quantity, transaction_type, price, created_at)
                VALUES (%s, %s, 100, 'PURCHASE_IN', 2000, %s);
                """,
                (admin_id, item1_id, d2_ts),
            )
            cur.execute(
                """
                INSERT INTO inventory_transaction (user_id, item_id, quantity, transaction_type, price, created_at)
                VALUES (%s, %s, 50, 'OUT', NULL, %s);
                """,
                (admin_id, item1_id, d3_ts),
            )
            cur.execute(
                """
                INSERT INTO inventory_transaction (user_id, item_id, quantity, transaction_type, price, created_at)
                VALUES (%s, %s, 10, 'SCRAP_OUT', NULL, %s);
                """,
                (admin_id, item1_id, d3_ts + timedelta(minutes=5)),
            )

            # Create HIST-LATER-2 later on 1405/03/25 with OPENING 20 @ 5000 (must NOT appear on 1405/02/15!)
            cur.execute(
                """
                INSERT INTO item (item_code, category_id, location, created_at)
                VALUES ('HIST-LATER-2', %s, 'H2', %s)
                RETURNING id;
                """,
                (cat_res, d4_ts),
            )
            item2_id = cur.fetchone()["id"]
            cur.execute(
                "INSERT INTO electronic_item (item_id, model, package_size) VALUES (%s, '22k', '0805');",
                (item2_id,),
            )
            cur.execute(
                """
                INSERT INTO inventory_transaction (user_id, item_id, quantity, transaction_type, price, created_at)
                VALUES (%s, %s, 20, 'OPENING', 5000, %s);
                """,
                (admin_id, item2_id, d4_ts),
            )

            # Verify wac_after & lpc_after snapshots stored directly in inventory_transaction
            cur.execute(
                """
                SELECT transaction_type, stock_after, wac_after, lpc_after
                  FROM inventory_transaction
                 WHERE item_id = %s
                 ORDER BY created_at ASC, id ASC;
                """,
                (item1_id,),
            )
            tx_rows = cur.fetchall()
            self.assertEqual(len(tx_rows), 4)
            self.assertEqual(tx_rows[0]["stock_after"], 100)
            self.assertAlmostEqual(float(tx_rows[0]["wac_after"]), 1000.0)
            self.assertEqual(tx_rows[1]["stock_after"], 200)
            self.assertAlmostEqual(float(tx_rows[1]["wac_after"]), 1500.0)
            self.assertAlmostEqual(float(tx_rows[1]["lpc_after"]), 2000.0)
            self.assertEqual(tx_rows[3]["stock_after"], 140)
            self.assertAlmostEqual(float(tx_rows[3]["wac_after"]), 1500.0)
            self.assertAlmostEqual(float(tx_rows[3]["lpc_after"]), 2000.0)

        # Query as_of_date = 1405/01/10 -> only HIST-ITEM-1 (qty=100, wac=1000, lpc=1000)
        r1 = self.client.get("/api/items?as_of_date=1405/01/10").get_json()
        self.assertEqual(r1["as_of_date"], "1405/01/10")
        self.assertEqual([it["item_code"] for it in r1["items"]], ["HIST-ITEM-1"])
        self.assertEqual(r1["items"][0]["quantity"], 100)
        self.assertAlmostEqual(r1["items"][0]["weighted_avg_cost"], 1000.0)
        self.assertAlmostEqual(r1["summary"]["wac_known_value"], 100000.0)

        # Query as_of_date = 1405/02/15 -> HIST-ITEM-1 (qty=200, wac=1500, lpc=2000), HIST-LATER-2 excluded
        r2 = self.client.get("/api/items?as_of_date=1405/02/15").get_json()
        self.assertEqual([it["item_code"] for it in r2["items"]], ["HIST-ITEM-1"])
        self.assertEqual(r2["items"][0]["quantity"], 200)
        self.assertAlmostEqual(r2["items"][0]["weighted_avg_cost"], 1500.0)
        self.assertAlmostEqual(r2["items"][0]["last_purchase_cost"], 2000.0)
        self.assertAlmostEqual(r2["summary"]["wac_known_value"], 300000.0)
        self.assertAlmostEqual(r2["summary"]["lpc_known_value"], 400000.0)

        # Query as_of_date = 1405/03/25 -> both historical items present, qty=140 + 20 = 160
        r4 = self.client.get("/api/items?as_of_date=1405/03/25&in_stock_only=true").get_json()
        self.assertEqual({it["item_code"] for it in r4["items"]}, {"HIST-ITEM-1", "HIST-LATER-2"})
        self.assertEqual(r4["summary"]["total_quantity"], 160)
        # 140 * 1500 + 20 * 5000 = 210000 + 100000 = 310000
        self.assertAlmostEqual(r4["summary"]["wac_known_value"], 310000.0)

        # Invalid as_of_date returns HTTP 400
        bad_date = self.client.get("/api/items?as_of_date=1405/12/30")
        self.assertEqual(bad_date.status_code, 400)

        # Export historical inventory as of 1405/02/15 -> verify filename and workbook contents
        exp_hist = self.client.get("/api/export/inventory?as_of_date=1405/02/15")
        self.assertEqual(exp_hist.status_code, 200)
        self.assertIn("inventory_report_as_of_14050215.xlsx", exp_hist.headers["Content-Disposition"])
        wb_hist = load_workbook(BytesIO(exp_hist.data))
        ws_hist = wb_hist.active
        self.assertEqual(ws_hist.cell(row=2, column=1).value, "HIST-ITEM-1")
        self.assertEqual(ws_hist.cell(row=ws_hist.max_row, column=ws_hist.max_column).value.startswith("As of Date: 1405/02/15"), True)

        # Verify /reports UI exposes historical Jalali controls and valuation summary bar
        reports_html = self.client.get("/reports").get_data(as_text=True)
        for token in ("r-as-of-date", "r-dl-as-of", "ex-as-of-date", "ex-in-stock-only", "ex-valuation-bar"):
            self.assertIn(token, reports_html)

    def test_12_custom_parts_files_and_serialized_assemblies(self):
        self.login_admin()

        # 1) Create categories for custom_part and assembled_item (multilingual support)
        custom_root = self.client.post("/api/categories", json={"name": "قطعات ساختگی"}).get_json()["category"]
        custom_leaf = self.client.post(
            "/api/categories",
            json={"name": "بدنه فلزی", "parent_id": custom_root["id"], "spec_type": "custom_part"},
        ).get_json()["category"]
        self.assertEqual(custom_leaf["spec_type"], "custom_part")

        asm_root = self.client.post("/api/categories", json={"name": "قطعات اسمبلی"}).get_json()["category"]
        asm_leaf = self.client.post(
            "/api/categories",
            json={"name": "ماژول مکانیکی", "parent_id": asm_root["id"], "spec_type": "assembled_item"},
        ).get_json()["category"]
        self.assertEqual(asm_leaf["spec_type"], "assembled_item")

        # 2) Create custom_part with name + free-text material
        cp_resp = self.client.post(
            "/api/items",
            json={
                "item_code": "CST-CHASSIS-01",
                "category_id": custom_leaf["id"],
                "location": "C-10",
                "specs": {
                    "name": "شاسی آلومینیومی CNC",
                    "material": "آلومینیوم 7075 آنودایز مشکی",
                },
                "description": "ساخت کارگاه تراشکاری",
            },
        )
        self.assertEqual(cp_resp.status_code, 201, cp_resp.get_data(as_text=True))
        cp_item = cp_resp.get_json()["item"]
        cp_id = cp_item["id"]
        self.assertEqual(cp_item["item_type"], "custom_part")
        self.assertEqual(cp_item["specs"]["name"], "شاسی آلومینیومی CNC")
        self.assertEqual(cp_item["specs"]["material"], "آلومینیوم 7075 آنودایز مشکی")
        self.assertFalse(cp_item["specs"]["has_pdf"])
        self.assertFalse(cp_item["specs"]["has_step"])

        # Reject invalid extension
        bad_file_resp = self.client.post(
            f"/api/items/{cp_id}/files/pdf",
            data={"file": (BytesIO(b"hello"), "notes.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_file_resp.status_code, 400)

        # Upload valid PDF + STEP design files
        pdf_bytes = b"%PDF-1.4\n%fake drawing\n%%EOF"
        step_bytes = b"ISO-10303-21;\nHEADER;\nENDSEC;\nEND-ISO-10303-21;"
        up_pdf = self.client.post(
            f"/api/items/{cp_id}/files/pdf",
            data={"file": (BytesIO(pdf_bytes), "chassis_rev2.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(up_pdf.status_code, 200)
        self.assertTrue(up_pdf.get_json()["item"]["specs"]["has_pdf"])

        up_step = self.client.post(
            f"/api/items/{cp_id}/files/step",
            data={"file": (BytesIO(step_bytes), "chassis_rev2.step")},
            content_type="multipart/form-data",
        )
        self.assertEqual(up_step.status_code, 200)
        up_step_item = up_step.get_json()["item"]
        self.assertTrue(up_step_item["specs"]["has_pdf"])
        self.assertTrue(up_step_item["specs"]["has_step"])
        self.assertEqual(up_step_item["specs"]["pdf_original_name"], "chassis_rev2.pdf")
        self.assertEqual(up_step_item["specs"]["step_original_name"], "chassis_rev2.step")

        # Download & verify bytes
        dl_pdf = self.client.get(f"/api/items/{cp_id}/files/pdf")
        self.assertEqual(dl_pdf.status_code, 200)
        self.assertEqual(dl_pdf.data, pdf_bytes)
        dl_step = self.client.get(f"/api/items/{cp_id}/files/step")
        self.assertEqual(dl_step.status_code, 200)
        self.assertEqual(dl_step.data, step_bytes)

        # PUT metadata update preserves attached PDF/STEP files
        upd_cp = self.client.put(
            f"/api/items/{cp_id}",
            json={
                "item_code": "CST-CHASSIS-01",
                "category_id": custom_leaf["id"],
                "location": "C-11",
                "specs": {
                    "name": "شاسی آلومینیومی CNC سری 2",
                    "material": "آلومینیوم 7075",
                },
            },
        )
        self.assertEqual(upd_cp.status_code, 200)
        upd_item = upd_cp.get_json()["item"]
        self.assertTrue(upd_item["specs"]["has_pdf"])
        self.assertTrue(upd_item["specs"]["has_step"])

        # Delete STEP file and verify 404 on download
        del_step = self.client.delete(f"/api/items/{cp_id}/files/step")
        self.assertEqual(del_step.status_code, 200)
        self.assertFalse(del_step.get_json()["item"]["specs"]["has_step"])
        self.assertEqual(self.client.get(f"/api/items/{cp_id}/files/step").status_code, 404)

        # Search by custom part name and material
        s_cp = self.client.get("/api/items?item_type=custom_part&search=7075").get_json()
        self.assertEqual([x["item_code"] for x in s_cp["items"]], ["CST-CHASSIS-01"])

        # 3) Stock components for assembly build
        # Purchase 10x CST-CHASSIS-01 @ 100000 Rial
        self.assertEqual(
            self.client.post(
                "/api/transactions",
                json={"item_id": cp_id, "transaction_type": "PURCHASE_IN", "quantity": 10, "price": 100000},
            ).status_code,
            201,
        )
        # Screw IMP-SCR-1 and Electronic 1003 already have stock & WAC; let's inspect exact current qty & wac
        screw_item = self.client.get("/api/items?item_code=IMP-SCR-1").get_json()["items"][0]
        elec_item = self.client.get("/api/items?item_code=1003").get_json()["items"][0]
        cp_before = self.client.get(f"/api/items/{cp_id}").get_json()["item"]["quantity"]
        scr_before = screw_item["quantity"]
        elec_before = elec_item["quantity"]

        expected_unit_cost = (
            2 * 100000.0
            + 4 * float(screw_item["weighted_avg_cost"])
            + 1 * float(elec_item["weighted_avg_cost"])
        )

        # 4) Create assembled_item with BOM components (2x custom_part + 4x screw + 1x electronic_item)
        asm_resp = self.client.post(
            "/api/items",
            json={
                "item_code": "ASM-UNIT-01",
                "category_id": asm_leaf["id"],
                "location": "A-01",
                "specs": {"name": "مجموعه شاسی کامل"},
                "components": [
                    {"component_item_id": cp_id, "quantity": 2},
                    {"component_item_id": screw_item["id"], "quantity": 4},
                    {"component_item_id": elec_item["id"], "quantity": 1},
                ],
            },
        )
        self.assertEqual(asm_resp.status_code, 201, asm_resp.get_data(as_text=True))
        asm_item = asm_resp.get_json()["item"]
        asm_id = asm_item["id"]
        self.assertEqual(asm_item["item_type"], "assembled_item")
        self.assertEqual(len(asm_item["components"]), 3)
        self.assertAlmostEqual(float(asm_item["assembly_cost_estimate"]["unit_cost"]), expected_unit_cost, places=2)

        # Test cycle prevention trigger: B includes ASM-UNIT-01, then updating ASM-UNIT-01 to include B fails
        asm_b = self.client.post(
            "/api/items",
            json={
                "item_code": "ASM-CYCLE-B",
                "category_id": asm_leaf["id"],
                "location": "A-02",
                "specs": {"name": "مجموعه فرعی"},
                "components": [{"component_item_id": asm_id, "quantity": 1}],
            },
        ).get_json()["item"]
        cycle_bad = self.client.put(
            f"/api/items/{asm_id}",
            json={
                "item_code": "ASM-UNIT-01",
                "category_id": asm_leaf["id"],
                "location": "A-01",
                "specs": {"name": "مجموعه شاسی کامل"},
                "components": [{"component_item_id": asm_b["id"], "quantity": 1}],
            },
        )
        self.assertEqual(cycle_bad.status_code, 400)

        # 5) Build 2 serialized units under ASM-UNIT-01
        build_resp = self.client.post(
            f"/api/items/{asm_id}/assemble",
            json={"serial_numbers": ["SN-MOD-001", "SN-MOD-002"], "notes": "سری تولید تست"},
        )
        self.assertEqual(build_resp.status_code, 201, build_resp.get_data(as_text=True))
        build_data = build_resp.get_json()
        self.assertEqual(len(build_data["built_units"]), 2)
        self.assertEqual(build_data["item"]["quantity"], 2)
        self.assertAlmostEqual(float(build_data["item"]["weighted_avg_cost"]), expected_unit_cost, places=2)

        # Check component stocks deducted accurately (2 units * qty)
        self.assertEqual(self.client.get(f"/api/items/{cp_id}").get_json()["item"]["quantity"], cp_before - 4)
        self.assertEqual(self.client.get(f"/api/items/{screw_item['id']}").get_json()["item"]["quantity"], scr_before - 8)
        self.assertEqual(self.client.get(f"/api/items/{elec_item['id']}").get_json()["item"]["quantity"], elec_before - 2)

        # Verify ASSEMBLY_OUT transactions carry assembly item_code + serial_number
        asm_out_txs = self.client.get("/api/transactions?transaction_type=ASSEMBLY_OUT").get_json()["transactions"]
        self.assertGreaterEqual(len(asm_out_txs), 6)
        descs = [t["description"] for t in asm_out_txs]
        self.assertTrue(any("ASM-UNIT-01" in d and "SN-MOD-001" in d for d in descs))
        self.assertTrue(any("ASM-UNIT-01" in d and "SN-MOD-002" in d for d in descs))

        # 6) Duplicate serial number rejected (409) and leaves stocks untouched
        dup_serial_resp = self.client.post(
            f"/api/items/{asm_id}/assemble",
            json={"serial_numbers": ["SN-MOD-001"]},
        )
        self.assertEqual(dup_serial_resp.status_code, 409)
        self.assertEqual(self.client.get(f"/api/items/{cp_id}").get_json()["item"]["quantity"], cp_before - 4)

        # 7) Insufficient component stock (attempt 10 units -> requires 20 custom parts when only 6 remain) rolls back atomically
        short_resp = self.client.post(
            f"/api/items/{asm_id}/assemble",
            json={"serial_numbers": [f"SN-SHORT-{i}" for i in range(10)]},
        )
        self.assertEqual(short_resp.status_code, 400)
        self.assertEqual(self.client.get(f"/api/items/{asm_id}").get_json()["item"]["quantity"], 2)
        self.assertEqual(self.client.get(f"/api/items/{cp_id}").get_json()["item"]["quantity"], cp_before - 4)
        self.assertEqual(self.client.get(f"/api/items/{screw_item['id']}").get_json()["item"]["quantity"], scr_before - 8)

        # 8) Missing component WAC produces NULL unit_cost on assembly (never treated as 0)
        unpriced = self.client.get("/api/items?item_code=UNPRICED-1").get_json()["items"][0]
        asm_unpriced = self.client.post(
            "/api/items",
            json={
                "item_code": "ASM-NOPRICE-1",
                "category_id": asm_leaf["id"],
                "location": "A-03",
                "specs": {"name": "اسمبلی بدون قیمت"},
                "components": [
                    {"component_item_id": cp_id, "quantity": 1},
                    {"component_item_id": unpriced["id"], "quantity": 1},
                ],
            },
        ).get_json()["item"]
        build_np = self.client.post(
            f"/api/items/{asm_unpriced['id']}/assemble",
            json={"serial_numbers": ["SN-NP-001"]},
        )
        self.assertEqual(build_np.status_code, 201)
        self.assertIsNone(build_np.get_json()["built_units"][0]["unit_cost"])
        self.assertIsNone(build_np.get_json()["item"]["weighted_avg_cost"])

        # 9) Serial-tracked OUT and SCRAP_OUT update unit status
        out_u1 = self.client.post(
            "/api/transactions",
            json={"item_id": asm_id, "transaction_type": "OUT", "quantity": 1, "serial_numbers": ["SN-MOD-001"]},
        )
        self.assertEqual(out_u1.status_code, 201)
        scrap_u2 = self.client.post(
            "/api/transactions",
            json={"item_id": asm_id, "transaction_type": "SCRAP_OUT", "quantity": 1, "serial_numbers": ["SN-MOD-002"]},
        )
        self.assertEqual(scrap_u2.status_code, 201)

        detail_after = self.client.get(f"/api/items/{asm_id}").get_json()["item"]
        self.assertEqual(detail_after["quantity"], 0)
        unit_statuses = {u["serial_number"]: u["status"] for u in detail_after["units"]}
        self.assertEqual(unit_statuses["SN-MOD-001"], "OUT")
        self.assertEqual(unit_statuses["SN-MOD-002"], "SCRAPPED")

        # 10) Search by serial_number + multi-sheet Excel export + 8-type templates + Excel import with components
        by_serial = self.client.get("/api/items?search=SN-MOD-001").get_json()["items"]
        self.assertEqual([x["item_code"] for x in by_serial], ["ASM-UNIT-01"])

        exp_all = self.client.get("/api/export/inventory")
        wb_exp = load_workbook(BytesIO(exp_all.data))
        self.assertIn("Custom Parts", wb_exp.sheetnames)
        self.assertIn("Assembled Items", wb_exp.sheetnames)
        cp_headers = [c.value for c in wb_exp["Custom Parts"][1]]
        self.assertIn("PDF Drawing", cp_headers)
        self.assertIn("STEP File", cp_headers)
        asm_headers = [c.value for c in wb_exp["Assembled Items"][1]]
        self.assertIn("Components (BOM)", asm_headers)
        self.assertIn("In-Stock Serial Numbers", asm_headers)

        for t_key in ("custom_part", "assembled_item"):
            tpl = self.client.get(f"/api/import/template/{t_key}")
            self.assertEqual(tpl.status_code, 200)

        # Import assembled_item via Excel with components column
        asm_imp_xlsx = _make_xlsx_bytes(
            ["item_code", "category", "sub_category", "name", "components", "location", "quantity"],
            [
                ["ASM-IMP-01", "قطعات اسمبلی", "ماژول مکانیکی", "مجموعه وارداتی", "CST-CHASSIS-01:1, IMP-SCR-1:2", "A-09", 0],
            ],
        )
        up_imp = self.client.post(
            "/api/import/upload",
            data={"file": (asm_imp_xlsx, "asm_import.xlsx"), "item_type": "assembled_item"},
            content_type="multipart/form-data",
        )
        self.assertEqual(up_imp.status_code, 200)
        imp_uid = up_imp.get_json()["upload_id"]
        conf_imp = self.client.post(
            "/api/import/confirm",
            json={"upload_id": imp_uid, "item_type": "assembled_item", "existing_policy": "skip"},
        )
        self.assertEqual(conf_imp.status_code, 200)
        self.assertEqual(conf_imp.get_json()["summary"]["created_items"], 1)
        imp_asm_row = self.client.get("/api/items?item_code=ASM-IMP-01").get_json()["items"][0]
        imp_asm_detail = self.client.get(f"/api/items/{imp_asm_row['id']}").get_json()["item"]
        self.assertEqual(len(imp_asm_detail["components"]), 2)

        # Verify exported Excel uses Persian labels & signed quantities for ASSEMBLY_OUT and ASSEMBLY_IN
        exp_asm_out = self.client.get("/api/export/transactions?transaction_type=ASSEMBLY_OUT")
        self.assertEqual(exp_asm_out.status_code, 200)
        wb_asm_out = load_workbook(BytesIO(exp_asm_out.data)).active
        asm_out_headers = [c.value for c in wb_asm_out[1]]
        self.assertEqual(wb_asm_out.cell(row=2, column=asm_out_headers.index("Type") + 1).value, "مصرف در اسمبلی")
        self.assertLess(wb_asm_out.cell(row=2, column=asm_out_headers.index("Quantity") + 1).value, 0)

        exp_asm_in = self.client.get("/api/export/transactions?transaction_type=ASSEMBLY_IN")
        self.assertEqual(exp_asm_in.status_code, 200)
        wb_asm_in = load_workbook(BytesIO(exp_asm_in.data)).active
        asm_in_headers = [c.value for c in wb_asm_in[1]]
        self.assertEqual(wb_asm_in.cell(row=2, column=asm_in_headers.index("Type") + 1).value, "تولید اسمبلی")
        self.assertGreater(wb_asm_in.cell(row=2, column=asm_in_headers.index("Quantity") + 1).value, 0)

        # Verify transactions page HTML exposes ASSEMBLY_IN and ASSEMBLY_OUT filters with Persian labels
        tx_html = self.client.get("/transactions").get_data(as_text=True)
        self.assertIn("ASSEMBLY_IN", tx_html)
        self.assertIn("ASSEMBLY_OUT", tx_html)
        self.assertIn("تولید اسمبلی", tx_html)
        self.assertIn("مصرف در اسمبلی", tx_html)

    def test_13_assembly_bom_excel_upload_for_item_modal(self):
        self.login_admin()

        # 1) Template endpoint returns valid .xlsx with item_code and quantity headers
        tpl = self.client.get("/api/items/assembly-bom-template")
        self.assertEqual(tpl.status_code, 200)
        wb_tpl = load_workbook(BytesIO(tpl.data))
        self.assertIn("Assembly BOM", wb_tpl.sheetnames)
        self.assertEqual([c.value for c in wb_tpl["Assembly BOM"][1]], ["item_code", "quantity"])

        # 2) Reject non-.xlsx extension & missing columns
        bad_ext = self.client.post(
            "/api/items/parse-assembly-bom",
            data={"file": (BytesIO(b"item_code,quantity\n1002,1\n"), "bom.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_ext.status_code, 400)

        missing_col_xlsx = _make_xlsx_bytes(["part_code", "desc"], [["1002", "no qty col"]])
        bad_cols = self.client.post(
            "/api/items/parse-assembly-bom",
            data={"file": (missing_col_xlsx, "missing_qty.xlsx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_cols.status_code, 400)

        # 3) Parse Persian/mixed BOM xlsx with duplicate item codes, unknown code, invalid qty, and self-reference
        asm_existing = self.client.get("/api/items?item_code=ASM-UNIT-01").get_json()["items"][0]
        bom_xlsx = _make_xlsx_bytes(
            ["کد قطعه", "تعداد"],
            [
                ["CST-CHASSIS-01", 2],
                ["CST-CHASSIS-01", "۱"],   # Persian numeral merged => total 3
                ["IMP-SCR-1", 4],
                ["NO-SUCH-CODE", 5],
                ["ASM-UNIT-01", 1],        # excluded via exclude_item_id
                ["1002", -2],              # invalid negative qty
            ],
        )
        parsed_resp = self.client.post(
            "/api/items/parse-assembly-bom",
            data={
                "file": (bom_xlsx, "asm_bom_fa.xlsx"),
                "exclude_item_id": str(asm_existing["id"]),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(parsed_resp.status_code, 200, parsed_resp.get_data(as_text=True))
        pj = parsed_resp.get_json()
        self.assertEqual(pj["summary"]["matched_count"], 2)
        self.assertEqual(pj["summary"]["unknown_count"], 1)
        self.assertEqual(pj["summary"]["self_reference_count"], 1)
        self.assertEqual(pj["summary"]["invalid_count"], 1)
        self.assertEqual(pj["summary"]["merged_duplicate_rows"], 1)

        by_code = {c["item_code"]: c for c in pj["components"]}
        self.assertEqual(by_code["CST-CHASSIS-01"]["quantity"], 3)
        self.assertEqual(by_code["IMP-SCR-1"]["quantity"], 4)
        self.assertEqual([u["item_code"] for u in pj["unknown_codes"]], ["NO-SUCH-CODE"])
        self.assertEqual([s["item_code"] for s in pj["self_reference_rows"]], ["ASM-UNIT-01"])

        # 4) Create a new assembled_item directly using parsed BOM components
        asm_leaf = self._get_category_by_path("قطعات اسمبلی > ماژول مکانیکی")["id"]
        created_asm = self.client.post(
            "/api/items",
            json={
                "item_code": "ASM-XLSX-BOM-01",
                "category_id": asm_leaf,
                "location": "A-12",
                "specs": {"name": "اسمبلی واردشده از اکسل BOM"},
                "components": [
                    {"component_item_id": c["component_item_id"], "quantity": c["quantity"]}
                    for c in pj["components"]
                ],
            },
        )
        self.assertEqual(created_asm.status_code, 201, created_asm.get_data(as_text=True))
        created_detail = created_asm.get_json()["item"]
        self.assertEqual(len(created_detail["components"]), 2)

        # 5) Verify frontend exposes BOM upload endpoints in spec_ui.js
        spec_js = self.client.get("/static/js/spec_ui.js").get_data(as_text=True)
        self.assertIn("/api/items/parse-assembly-bom", spec_js)
        self.assertIn("/api/items/assembly-bom-template", spec_js)

    def test_14_security_hardening(self):
        self.login_admin()

        # 1) Passwords in DB must be hashed (scrypt/pbkdf2), never plaintext
        db = self.app.extensions["db"]
        with db.cursor() as cur:
            cur.execute("SELECT user_name, password_hash, is_active, token_version FROM app_user WHERE user_name IN ('admin', 'sara');")
            users_db = {r["user_name"]: dict(r) for r in cur.fetchall()}

        self.assertTrue(
            users_db["admin"]["password_hash"].startswith(("scrypt:", "pbkdf2:")),
            users_db["admin"]["password_hash"],
        )
        self.assertNotEqual(users_db["admin"]["password_hash"], "Admin@1234")
        self.assertTrue(users_db["sara"]["password_hash"].startswith(("scrypt:", "pbkdf2:")))

        # Password strength policy rejected on weak passwords
        weak_create = self.client.post(
            "/api/users",
            json={
                "first_name": "Weak",
                "last_name": "User",
                "user_name": "weakuser1",
                "password": "onlyletters",
            },
        )
        self.assertEqual(weak_create.status_code, 400)
        short_create = self.client.post(
            "/api/users",
            json={
                "first_name": "Short",
                "last_name": "User",
                "user_name": "weakuser2",
                "password": "ab1",
            },
        )
        self.assertEqual(short_create.status_code, 400)

        # Create a dedicated test user to verify blocking & password reset session invalidation
        sec_user_resp = self.client.post(
            "/api/users",
            json={
                "first_name": "Ali",
                "last_name": "Operator",
                "user_name": "ali_sec",
                "password": "AliPass123",
            },
        )
        self.assertEqual(sec_user_resp.status_code, 201)
        ali_id = sec_user_resp.get_json()["user"]["id"]

        # 2) CSRF protection: missing/wrong X-CSRF-Token returns 403
        cat_res = self._get_category_by_path("Electronic > Resistor")["id"]
        no_csrf = self.client.post(
            "/api/items",
            json={
                "item_code": "NO-CSRF-BLOCKED",
                "category_id": cat_res,
                "location": "S1",
                "specs": {"model": "X"},
            },
            skip_csrf=True,
        )
        self.assertEqual(no_csrf.status_code, 403)
        bad_csrf = self.client.post(
            "/api/items",
            json={
                "item_code": "BAD-CSRF-BLOCKED",
                "category_id": cat_res,
                "location": "S1",
                "specs": {"model": "X"},
            },
            headers={"X-CSRF-Token": "wrong-token"},
            skip_csrf=True,
        )
        self.assertEqual(bad_csrf.status_code, 403)

        # 3) Open redirect safety check & external login.js CSP compliance
        for bad_next in ("//evil.com", "/\\evil.com", "https://evil.com", "javascript:alert(1)"):
            self.assertEqual(sanitize_next_url(bad_next), "/")
        self.assertEqual(sanitize_next_url("/inventory?page=2"), "/inventory?page=2")
        login_html = self.client.get("/login", follow_redirects=False)
        # Logout first to inspect /login response & headers
        self.client.post("/api/auth/logout")
        login_page = self.client.get("/login")
        self.assertEqual(login_page.status_code, 200)
        login_body = login_page.get_data(as_text=True)
        self.assertIn('meta name="csrf-token"', login_body)
        self.assertIn("/static/js/pages/login.js", login_body)
        self.assertNotIn("window.location.href = nextUrl", login_body)
        self.assertEqual(login_page.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(login_page.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("script-src 'self'", login_page.headers.get("Content-Security-Policy", ""))

        # 4) Login rate limiting (429 + Retry-After after 5 failed attempts from isolated IP)
        with self.app.test_client() as brute_client:
            env = {"REMOTE_ADDR": "198.51.100.77"}
            for _ in range(5):
                r_fail = brute_client.post(
                    "/api/auth/login",
                    json={"user_name": "ali_sec", "password": "WrongPassword9"},
                    environ_base=env,
                )
                self.assertEqual(r_fail.status_code, 401)
            r_limited = brute_client.post(
                "/api/auth/login",
                json={"user_name": "ali_sec", "password": "WrongPassword9"},
                environ_base=env,
            )
            self.assertEqual(r_limited.status_code, 429)
            self.assertIn("Retry-After", r_limited.headers)

        # 5) Session invalidation via user blocking & password change + employee users privacy
        ali_client1 = self.app.test_client()
        ali_client2 = self.app.test_client()
        self.assertEqual(
            ali_client1.post("/api/auth/login", json={"user_name": "ali_sec", "password": "AliPass123"}).status_code,
            200,
        )
        self.assertEqual(
            ali_client2.post("/api/auth/login", json={"user_name": "ali_sec", "password": "AliPass123"}).status_code,
            200,
        )
        # Employee is blocked from accessing user directory (/api/users)
        self.assertEqual(ali_client1.get("/api/users").status_code, 403)

        # Ali changes password in client1 -> client2 session invalidated (401) via token_version bump!
        chg = ali_client1.put(
            "/api/users/me/password",
            json={"current_password": "AliPass123", "new_password": "AliPassNew456"},
        )
        self.assertEqual(chg.status_code, 200)
        self.assertEqual(ali_client2.get("/api/auth/me").status_code, 401)
        self.assertEqual(ali_client1.get("/api/auth/me").status_code, 200)

        # Admin blocks ali_sec -> ali_client1 session immediately fails (401) and re-login returns 403
        self.login_admin()
        admin_me = self.client.get("/api/auth/me").get_json()["user"]
        self.assertEqual(
            self.client.patch(f"/api/users/{admin_me['id']}/status", json={"is_active": False}).status_code,
            400,
        )
        block_resp = self.client.patch(
            f"/api/users/{ali_id}/status",
            json={"is_active": False},
        )
        self.assertEqual(block_resp.status_code, 200)
        self.assertFalse(block_resp.get_json()["user"]["is_active"])
        self.assertEqual(ali_client1.get("/api/auth/me").status_code, 401)

        relogin_blocked = ali_client1.post(
            "/api/auth/login",
            json={"user_name": "ali_sec", "password": "AliPassNew456"},
        )
        self.assertEqual(relogin_blocked.status_code, 403)

        # Re-activate ali_sec for clean audit log completion
        self.assertEqual(
            self.client.patch(f"/api/users/{ali_id}/status", json={"is_active": True}).status_code,
            200,
        )

        # 6) Magic bytes validation (spoofed PDF, spoofed STEP, spoofed XLSX) & sandbox CSP on PDF
        cp_item = self.client.get("/api/items?item_code=CST-CHASSIS-01").get_json()["items"][0]
        fake_pdf = self.client.post(
            f"/api/items/{cp_item['id']}/files/pdf",
            data={"file": (BytesIO(b"<script>alert(1)</script>"), "evil.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(fake_pdf.status_code, 400)

        fake_step = self.client.post(
            f"/api/items/{cp_item['id']}/files/step",
            data={"file": (BytesIO(b"\x00\x01\x02not-step-data"), "evil.step")},
            content_type="multipart/form-data",
        )
        self.assertEqual(fake_step.status_code, 400)

        fake_xlsx = self.client.post(
            "/api/items/parse-assembly-bom",
            data={"file": (BytesIO(b"not a zip archive"), "fake.xlsx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(fake_xlsx.status_code, 400)

        inline_pdf = self.client.get(f"/api/items/{cp_item['id']}/files/pdf")
        self.assertEqual(inline_pdf.status_code, 200)
        self.assertEqual(inline_pdf.headers.get("Content-Security-Policy"), "sandbox")
        inline_pdf.close()

        # 7) Formula injection neutralization in Excel export while numeric quantities stay numeric
        formula_item = self.client.post(
            "/api/items",
            json={
                "item_code": "=EVIL-CODE",
                "category_id": cat_res,
                "location": "@LOC",
                "specs": {"model": "+1+1"},
                "description": "=CMD('calc')",
            },
        ).get_json()["item"]
        self.client.post(
            "/api/transactions",
            json={
                "item_id": formula_item["id"],
                "transaction_type": "PURCHASE_IN",
                "quantity": 5,
                "price": 1000,
                "description": "=SUM(1,2)",
            },
        )
        exp_f_inv = self.client.get(f"/api/export/inventory?item_code=EVIL-CODE")
        ws_f_inv = load_workbook(BytesIO(exp_f_inv.data)).active
        inv_headers = [c.value for c in ws_f_inv[1]]
        self.assertEqual(ws_f_inv.cell(row=2, column=1).value, "'=EVIL-CODE")
        self.assertEqual(ws_f_inv.cell(row=2, column=inv_headers.index("Description") + 1).value, "'=CMD('calc')")

        exp_f_tx = self.client.get(f"/api/export/transactions?item_id={formula_item['id']}")
        ws_f_tx = load_workbook(BytesIO(exp_f_tx.data)).active
        tx_f_headers = [c.value for c in ws_f_tx[1]]
        self.assertEqual(ws_f_tx.cell(row=2, column=tx_f_headers.index("Description") + 1).value, "'=SUM(1,2)")
        self.assertEqual(ws_f_tx.cell(row=2, column=tx_f_headers.index("Quantity") + 1).value, 5)

        # 8) Security audit logs capture key events cleanly
        audit_resp = self.client.get("/api/audit-logs?page_size=100")
        self.assertEqual(audit_resp.status_code, 200)
        event_types = {row["event_type"] for row in audit_resp.get_json()["logs"]}
        for expected_evt in (
            "LOGIN_SUCCESS",
            "LOGIN_FAILED",
            "LOGIN_RATE_LIMITED",
            "CSRF_REJECTED",
            "USER_CREATED",
            "PASSWORD_CHANGED",
            "USER_DEACTIVATED",
            "LOGIN_BLOCKED_INACTIVE",
            "FILE_DOWNLOADED",
        ):
            self.assertIn(expected_evt, event_types)
        sec_log_path = Path(self.tmp_instance) / "logs" / "security.log"
        self.assertTrue(sec_log_path.exists())

    def test_15_deployment_branding_health_and_env_config(self):
        import logging
        import os
        import tempfile
        import yaml
        from unittest.mock import patch
        import database_init
        from ims import create_app
        from ims.config import load_db_config

        repo_root = Path(__file__).resolve().parent.parent

        # 1) Unauthenticated /api/health verifies PostgreSQL pool connectivity
        anon_client = self.app.test_client()
        health_resp = anon_client.get("/api/health")
        self.assertEqual(health_resp.status_code, 200)
        self.assertEqual(health_resp.get_json(), {"status": "ok"})

        # 2) Default branding endpoints serve valid CSS and logo
        css_resp = anon_client.get("/brand/theme.css")
        self.assertEqual(css_resp.status_code, 200)
        self.assertIn("text/css", css_resp.headers.get("Content-Type", ""))
        self.assertIn("--brand-green: #14B45A;", css_resp.get_data(as_text=True))
        logo_resp = anon_client.get("/brand/logo")
        self.assertEqual(logo_resp.status_code, 200)
        self.assertEqual(logo_resp.headers.get("Content-Type"), "image/jpeg")
        logo_resp.close()

        # 3) Afra branding profile renders Afra title, palette, and custom logo route
        afra_brand_dir = repo_root / "deployment" / "branding" / "afra"
        self.assertTrue((afra_brand_dir / "brand.yaml").is_file())
        self.assertTrue((afra_brand_dir / "logo.jpg").is_file())

        with tempfile.TemporaryDirectory(prefix="ims_afra_test_") as tmp_afra_inst:
            afra_app = create_app(
                {
                    "TESTING": True,
                    "INSTANCE_DIR": tmp_afra_inst,
                    "BRAND_DIR": str(afra_brand_dir),
                    "DB_CONFIG": dict(self.app.config["DB_CONFIG"]),
                    "DB_POOL_MIN": 1,
                    "DB_POOL_MAX": 2,
                }
            )
            try:
                afra_client = afra_app.test_client()
                login_html = afra_client.get("/login").get_data(as_text=True)
                self.assertIn("ورود به سامانه مدیریت انبار افرا", login_html)
                self.assertIn("/brand/logo", login_html)
                afra_logo = afra_client.get("/brand/logo")
                self.assertEqual(afra_logo.status_code, 200)
                self.assertGreater(len(afra_logo.data), 1000)
                afra_logo.close()
            finally:
                afra_app.extensions["db"].close()
                for handler in list(logging.getLogger("ims.security").handlers):
                    logging.getLogger("ims.security").removeHandler(handler)
                    handler.close()

        # 4) Second company custom palette + SVG logo + hex injection protection
        with tempfile.TemporaryDirectory(prefix="ims_brand2_") as tmp_b2:
            b2_dir = Path(tmp_b2) / "brand"
            b2_dir.mkdir(parents=True, exist_ok=True)
            (b2_dir / "logo.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>',
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {
                    "IMS_COMPANY_KEY": "sampleco",
                    "IMS_COMPANY_NAME": "نمونه",
                    "IMS_BRAND_TITLE": "سامانه مدیریت انبار نمونه",
                    "IMS_BRAND_PRIMARY_COLOR": "#0EA5E9",
                    "IMS_BRAND_SECONDARY_COLOR": "#123456; body{display:none}",
                },
                clear=False,
            ):
                b2_app = create_app(
                    {
                        "TESTING": True,
                        "INSTANCE_DIR": str(Path(tmp_b2) / "inst"),
                        "BRAND_DIR": str(b2_dir),
                        "DB_CONFIG": dict(self.app.config["DB_CONFIG"]),
                        "DB_POOL_MIN": 1,
                        "DB_POOL_MAX": 2,
                    }
                )
                try:
                    b2_client = b2_app.test_client()
                    b2_css = b2_client.get("/brand/theme.css").get_data(as_text=True)
                    self.assertIn("--brand-green: #0EA5E9;", b2_css)
                    self.assertIn("--brand-focus-ring: rgba(14, 165, 233, 0.2);", b2_css)
                    # Invalid secondary hex falls back safely to #FFC846 without CSS injection
                    self.assertIn("--brand-accent: #FFC846;", b2_css)
                    self.assertNotIn("display:none", b2_css)
                    b2_svg = b2_client.get("/brand/logo")
                    self.assertEqual(b2_svg.status_code, 200)
                    self.assertIn("image/svg+xml", b2_svg.headers.get("Content-Type", ""))
                    b2_svg.close()
                finally:
                    b2_app.extensions["db"].close()
                    for handler in list(logging.getLogger("ims.security").handlers):
                        logging.getLogger("ims.security").removeHandler(handler)
                        handler.close()

        # Re-attach original test logger cleanly
        from ims.security import configure_security_file_logger
        configure_security_file_logger(self.app.config["LOG_DIR"])

        # 5) Env-only DB config works without db_config.yaml on disk (Docker mode)
        missing_yaml = repo_root / "instance" / "does_not_exist_db_config.yaml"
        with patch.dict(
            os.environ,
            {
                "IMS_DB_CONFIG": str(missing_yaml),
                "IMS_DB_HOST": "db",
                "IMS_DB_PORT": "5432",
                "IMS_DB_NAME": "ims_afra",
                "IMS_DB_USER": "ims_afra_user",
                "IMS_DB_PASSWORD": "StrongDbPassword123",
            },
            clear=False,
        ):
            resolved_cfg = load_db_config(missing_yaml)
            self.assertEqual(resolved_cfg["host"], "db")
            self.assertEqual(resolved_cfg["dbname"], "ims_afra")
            self.assertEqual(resolved_cfg["user"], "ims_afra_user")
            self.assertEqual(database_init.get_connection_kwargs()["dbname"], "ims_afra")

        # 6) Reusable Docker Compose & central Nginx Compose structural invariants
        app_compose = yaml.safe_load((repo_root / "docker-compose.yml").read_text(encoding="utf-8"))
        for svc_name in ("db", "app"):
            svc = app_compose["services"][svc_name]
            self.assertNotIn("container_name", svc)
            self.assertNotIn("ports", svc)
        self.assertEqual(app_compose["services"]["db"]["networks"], ["internal"])
        self.assertTrue(app_compose["networks"]["internal"].get("internal"))
        self.assertTrue(app_compose["networks"]["ims_proxy"].get("external"))
        self.assertIn("postgres_data", app_compose["volumes"])
        self.assertIn("app_data", app_compose["volumes"])

        nginx_compose = yaml.safe_load(
            (repo_root / "deployment" / "nginx" / "docker-compose.yml").read_text(encoding="utf-8")
        )
        self.assertEqual(nginx_compose["name"], "ims-proxy")
        self.assertEqual(nginx_compose["services"]["nginx"]["ports"], ["80:80", "443:443"])
        self.assertTrue(nginx_compose["networks"]["ims_proxy"].get("external"))

    def test_16_hex_screw_washer_inner_outer_and_angle_bar(self):
        self.login_admin()

        # 1) Screw with new head_type = 'شش ضلعی' (including ZWNJ normalization & filter)
        cat_screw = self._get_category_by_path("Mechanical > Screw")["id"]
        hex_scr_resp = self.client.post(
            "/api/items",
            json={
                "item_code": "SCR-HEX-M6X20",
                "category_id": cat_screw,
                "location": "M1-HEX",
                "specs": {
                    "diameter": 6,
                    "length": 20,
                    "material": "STAINLESS_STEEL",
                    "head_type": "شش‌ضلعی",
                    "drive_type": "آلنی",
                },
            },
        )
        self.assertEqual(hex_scr_resp.status_code, 201, hex_scr_resp.get_data(as_text=True))
        hex_scr = hex_scr_resp.get_json()["item"]
        self.assertEqual(hex_scr["specs"]["head_type"], "شش ضلعی")
        self.assertIn("سر شش ضلعی", hex_scr["spec_summary"])

        hex_filtered = self.client.get("/api/items?item_type=screw&head_type=شش ضلعی").get_json()
        self.assertEqual([i["item_code"] for i in hex_filtered["items"]], ["SCR-HEX-M6X20"])

        # 2) Washer with inner_diameter & outer_diameter: validation, CRUD, range filter, and Excel export
        cat_washer = self._get_category_by_path("Mechanical > Washer")["id"]
        bad_wsh = self.client.post(
            "/api/items",
            json={
                "item_code": "WSH-BAD-1",
                "category_id": cat_washer,
                "location": "M4-02",
                "specs": {
                    "inner_diameter": 8,
                    "outer_diameter": 8,
                    "washer_type": "PLAIN",
                    "material": "IRON",
                },
            },
        )
        self.assertEqual(bad_wsh.status_code, 400)
        self.assertIn("strictly greater than inner diameter", bad_wsh.get_json()["error"])

        ok_wsh_resp = self.client.post(
            "/api/items",
            json={
                "item_code": "WSH-6.4X18",
                "category_id": cat_washer,
                "location": "M4-03",
                "specs": {
                    "inner_diameter": 6.4,
                    "outer_diameter": 18,
                    "washer_type": "PLAIN",
                    "material": "IRON",
                },
            },
        )
        self.assertEqual(ok_wsh_resp.status_code, 201, ok_wsh_resp.get_data(as_text=True))
        ok_wsh = ok_wsh_resp.get_json()["item"]
        self.assertAlmostEqual(float(ok_wsh["specs"]["inner_diameter"]), 6.4)
        self.assertAlmostEqual(float(ok_wsh["specs"]["outer_diameter"]), 18.0)
        self.assertIn("داخلی 6.4 × خارجی 18 mm", ok_wsh["spec_summary"])

        wsh_filtered = self.client.get(
            "/api/items?item_type=washer&min_inner_diameter=6&max_outer_diameter=20"
        ).get_json()
        self.assertEqual([i["item_code"] for i in wsh_filtered["items"]], ["WSH-6.4X18"])

        exp_washer = self.client.get("/api/export/inventory?item_type=washer")
        self.assertEqual(exp_washer.status_code, 200)
        wb_wsh = load_workbook(BytesIO(exp_washer.data))
        wsh_headers = [c.value for c in wb_wsh["Washers"][1]]
        self.assertIn("Inner Diameter (mm)", wsh_headers)
        self.assertIn("Outer Diameter (mm)", wsh_headers)
        self.assertNotIn("Diameter (mm)", wsh_headers)

        # 3) Angle Bar ('نبشی') subcategory under Mechanical: category auto-detection, CRUD, Persian 'آلمینیوم' spelling,
        # invalid material rejection, Excel import/export, and PostgreSQL trigger protection.
        mech_fa_root = self._get_category_by_path("مکانیک")["id"]
        nabshi_cat_resp = self.client.post(
            "/api/categories",
            json={"name": "نبشی", "parent_id": mech_fa_root},
        )
        self.assertEqual(nabshi_cat_resp.status_code, 201, nabshi_cat_resp.get_data(as_text=True))
        nabshi_cat = nabshi_cat_resp.get_json()["category"]
        self.assertEqual(nabshi_cat["spec_type"], "angle_bar")

        ang_al_resp = self.client.post(
            "/api/items",
            json={
                "item_code": "ANG-AL-150X40",
                "category_id": nabshi_cat["id"],
                "location": "M6-01",
                "specs": {
                    "length": 150,
                    "width": 40,
                    "material": "آلمینیوم",
                },
            },
        )
        self.assertEqual(ang_al_resp.status_code, 201, ang_al_resp.get_data(as_text=True))
        ang_al = ang_al_resp.get_json()["item"]
        self.assertEqual(ang_al["item_type"], "angle_bar")
        self.assertEqual(ang_al["item_type_label_fa"], "نبشی")
        self.assertAlmostEqual(float(ang_al["specs"]["length"]), 150.0)
        self.assertAlmostEqual(float(ang_al["specs"]["width"]), 40.0)
        self.assertEqual(ang_al["specs"]["material"], "ALUMINUM")
        self.assertIn("طول 150 × عرض 40 mm", ang_al["spec_summary"])

        # Disallow materials outside ('ALUMINUM', 'IRON', 'PLASTIC') on angle_bar
        bad_ang_mat = self.client.post(
            "/api/items",
            json={
                "item_code": "ANG-BAD-MAT",
                "category_id": nabshi_cat["id"],
                "location": "M6-02",
                "specs": {
                    "length": 100,
                    "width": 25,
                    "material": "STAINLESS_STEEL",
                },
            },
        )
        self.assertEqual(bad_ang_mat.status_code, 400)

        # Import Iron & Plastic angle bars via Excel with Persian column headers
        ang_xlsx = _make_xlsx_bytes(
            ["کد قطعه", "دسته بندی", "زیر دسته", "طول", "عرض", "جنس", "محل نگهداری", "تعداد", "قیمت"],
            [
                ["ANG-FE-200X50", "مکانیک", "نبشی", 200, 50, "آهن", "M6-03", 30, 120000],
                ["ANG-PL-80X20", "مکانیک", "نبشی", 80, 20, "پلاستیک", "M6-04", 60, 45000],
            ],
        )
        conf_ang = self._upload_and_import_type("angle_bar", ang_xlsx, "angle_bars.xlsx")
        self.assertEqual(conf_ang["summary"]["created_items"], 2, conf_ang)
        self.assertEqual(conf_ang["summary"]["failed_rows"], 0)

        # Filter angle_bar by width range and material
        ang_filtered = self.client.get(
            "/api/items?item_type=angle_bar&min_width=35&max_width=45&material=ALUMINUM"
        ).get_json()
        self.assertEqual([i["item_code"] for i in ang_filtered["items"]], ["ANG-AL-150X40"])

        # Export Angle Bars worksheet and verify columns
        exp_ang = self.client.get("/api/export/inventory?item_type=angle_bar")
        self.assertEqual(exp_ang.status_code, 200)
        wb_ang = load_workbook(BytesIO(exp_ang.data))
        self.assertIn("Angle Bars", wb_ang.sheetnames)
        ang_headers = [c.value for c in wb_ang["Angle Bars"][1]]
        self.assertIn("Length (mm)", ang_headers)
        self.assertIn("Width (mm)", ang_headers)
        self.assertIn("Material", ang_headers)

        # PostgreSQL trigger blocks inserting angle_bar spec row onto a screw item
        db = self.app.extensions["db"]
        with db.connection() as conn:
            with conn.cursor() as cur:
                with self.assertRaises(psycopg2.errors.RaiseException):
                    cur.execute(
                        "INSERT INTO angle_bar (item_id, length, width, material) VALUES (%s, 50, 20, 'IRON');",
                        (hex_scr["id"],),
                    )
                conn.rollback()

    def test_17_four_role_rbac_and_own_transaction_isolation(self):
        self.login_admin()

        # 1) Create accountant, warehouse_manager, and two employees
        acc_user = self.client.post(
            "/api/users",
            json={
                "first_name": "Mina",
                "last_name": "Accountant",
                "user_name": "mina_acc",
                "password": "PassUser123",
                "role_name": "accountant",
            },
        ).get_json()["user"]
        self.assertEqual(acc_user["role_name"], "accountant")

        wm_user = self.client.post(
            "/api/users",
            json={
                "first_name": "Reza",
                "last_name": "Manager",
                "user_name": "reza_wm",
                "password": "PassUser123",
                "role_name": "warehouse_manager",
            },
        ).get_json()["user"]
        self.assertEqual(wm_user["role_name"], "warehouse_manager")

        emp_a = self.client.post(
            "/api/users",
            json={
                "first_name": "Nima",
                "last_name": "StaffA",
                "user_name": "nima_emp",
                "password": "PassUser123",
                "role_name": "employee",
            },
        ).get_json()["user"]
        emp_b = self.client.post(
            "/api/users",
            json={
                "first_name": "Omid",
                "last_name": "StaffB",
                "user_name": "omid_emp",
                "password": "PassUser123",
                "role_name": "employee",
            },
        ).get_json()["user"]

        # Create a shared item & record OPENING by admin (qty +100)
        cat_res = self._get_category_by_path("Electronic > Resistor")["id"]
        shared_item = self.client.post(
            "/api/items",
            json={
                "item_code": "RBAC-SHARED-01",
                "category_id": cat_res,
                "location": "R-01",
                "specs": {"model": "4.7K", "package_size": "0603"},
            },
        ).get_json()["item"]
        sid = shared_item["id"]
        self.assertEqual(
            self.client.post(
                "/api/transactions",
                json={"item_id": sid, "transaction_type": "OPENING", "quantity": 100, "price": 2000},
            ).status_code,
            201,
        )

        # 2) Employee A records OUT 10, Employee B records OUT 15
        c_emp_a = self.app.test_client()
        c_emp_b = self.app.test_client()
        self.assertEqual(
            c_emp_a.post("/api/auth/login", json={"user_name": "nima_emp", "password": "PassUser123"}).status_code,
            200,
        )
        self.assertEqual(
            c_emp_b.post("/api/auth/login", json={"user_name": "omid_emp", "password": "PassUser123"}).status_code,
            200,
        )
        self.assertEqual(
            c_emp_a.post(
                "/api/transactions",
                json={"item_id": sid, "transaction_type": "OUT", "quantity": 10, "description": "Nima withdrawal"},
            ).status_code,
            201,
        )
        self.assertEqual(
            c_emp_b.post(
                "/api/transactions",
                json={"item_id": sid, "transaction_type": "OUT", "quantity": 15, "description": "Omid withdrawal"},
            ).status_code,
            201,
        )

        # 3) Employee A sees full warehouse stock (100 - 10 - 15 = 75) on inventory & item detail,
        #    but ONLY sees their own transaction in /api/transactions, dashboard, item detail, and analytics!
        emp_a_items = c_emp_a.get("/api/items?item_code=RBAC-SHARED-01").get_json()["items"]
        self.assertEqual(emp_a_items[0]["quantity"], 75)

        # Even if Employee A tries to spoof ?user_id=<emp_b_id>, server enforces user_id = emp_a["id"]
        emp_a_tx = c_emp_a.get(f"/api/transactions?user_id={emp_b['id']}").get_json()
        self.assertEqual(emp_a_tx["total"], 1)
        self.assertTrue(all(t["user_id"] == emp_a["id"] for t in emp_a_tx["transactions"]))

        emp_a_dash = c_emp_a.get("/api/dashboard/summary").get_json()
        self.assertEqual(emp_a_dash["metrics"]["total_tx_count"], 1)
        self.assertEqual(emp_a_dash["metrics"]["outgoing_tx_count"], 1)
        self.assertTrue(all(m["user_name"] == "nima_emp" for m in emp_a_dash["recent_movements"]))
        self.assertGreater(emp_a_dash["metrics"]["distinct_items"], 5)

        emp_a_detail = c_emp_a.get(f"/api/items/{sid}").get_json()["item"]
        self.assertEqual(emp_a_detail["quantity"], 75)
        self.assertEqual(len(emp_a_detail["transactions"]), 1)
        self.assertEqual(emp_a_detail["transactions"][0]["user_name"], "nima_emp")

        emp_a_analytics = c_emp_a.get("/api/reports/analytics").get_json()
        total_analytic_tx = sum(r["tx_count"] for r in emp_a_analytics["movement_summary"])
        self.assertEqual(total_analytic_tx, 1)

        # 4) Verify Accountant and Warehouse Manager have identical full operational & reporting access,
        #    personal /settings access, and NO access to /users or /api/audit-logs.
        for uname, expected_role in (("mina_acc", "accountant"), ("reza_wm", "warehouse_manager")):
            with self.app.test_client() as priv_c:
                lr = priv_c.post("/api/auth/login", json={"user_name": uname, "password": "PassUser123"})
                self.assertEqual(lr.status_code, 200)
                u_info = lr.get_json()["user"]
                self.assertEqual(u_info["role_name"], expected_role)
                self.assertFalse(u_info["is_admin"])
                self.assertTrue(u_info["can_export_excel"])
                self.assertTrue(u_info["can_import_excel"])
                self.assertTrue(u_info["can_view_all_transactions"])

                # Allowed operational, Excel import/export, category edit, and personal settings
                self.assertEqual(priv_c.get("/excel").status_code, 200)
                self.assertEqual(priv_c.get("/api/import/template/screw").status_code, 200)
                self.assertEqual(priv_c.get("/api/export/inventory").status_code, 200)
                self.assertEqual(priv_c.get("/api/export/transactions").status_code, 200)
                self.assertEqual(priv_c.get("/api/items/assembly-bom-template").status_code, 200)
                self.assertEqual(priv_c.get("/settings").status_code, 200)

                # Sees ALL 3 transactions (admin + emp_a + emp_b) on RBAC-SHARED-01
                detail_priv = priv_c.get(f"/api/items/{sid}").get_json()["item"]
                self.assertEqual(len(detail_priv["transactions"]), 3)
                tx_priv = priv_c.get(f"/api/transactions?item_id={sid}").get_json()
                self.assertEqual(tx_priv["total"], 3)

                # GET /api/users works for transaction filter dropdown without leaking admin-only fields
                u_list_resp = priv_c.get("/api/users")
                self.assertEqual(u_list_resp.status_code, 200)
                u_list = u_list_resp.get_json()["users"]
                self.assertNotIn("transaction_count", u_list[0])
                self.assertNotIn("role_name", u_list[0])

                # Blocked from user management & security audit logs
                self.assertEqual(priv_c.get("/users").status_code, 403)
                self.assertEqual(priv_c.get("/api/audit-logs").status_code, 403)
                self.assertEqual(
                    priv_c.post(
                        "/api/users",
                        json={
                            "first_name": "No",
                            "last_name": "Way",
                            "user_name": f"blocked_{uname}",
                            "password": "PassUser123",
                        },
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    priv_c.patch(f"/api/users/{emp_a['id']}/status", json={"is_active": False}).status_code,
                    403,
                )
                self.assertEqual(
                    priv_c.patch(f"/api/users/{emp_a['id']}/role", json={"role_name": "admin"}).status_code,
                    403,
                )

                dash_priv_html = priv_c.get("/").get_data(as_text=True)
                self.assertIn('href="/excel"', dash_priv_html)
                self.assertNotIn('href="/users"', dash_priv_html)
                self.assertIn('href="/settings"', dash_priv_html)

        # 5) Admin role update invalidates user's old session immediately and applies new role on re-login
        admin_me = self.client.get("/api/auth/me").get_json()["user"]
        self.assertEqual(
            self.client.patch(f"/api/users/{admin_me['id']}/role", json={"role_name": "employee"}).status_code,
            400,
        )
        promote_resp = self.client.patch(
            f"/api/users/{emp_a['id']}/role",
            json={"role_name": "warehouse_manager"},
        )
        self.assertEqual(promote_resp.status_code, 200)
        self.assertEqual(promote_resp.get_json()["user"]["role_name"], "warehouse_manager")
        # Old c_emp_a session is invalidated via token_version bump
        self.assertEqual(c_emp_a.get("/api/auth/me").status_code, 401)
        # Re-login grants warehouse_manager Excel export access
        self.assertEqual(
            c_emp_a.post("/api/auth/login", json={"user_name": "nima_emp", "password": "PassUser123"}).status_code,
            200,
        )
        self.assertEqual(c_emp_a.get("/api/export/inventory").status_code, 200)

    def test_18_dynamic_spec_templates_end_to_end(self):
        self.login_admin()

        # 1) RBAC: employee, accountant, and warehouse_manager get 403 on /spec-templates and write APIs;
        #    admin gets 200.
        for uname in ("omid_emp", "mina_acc", "reza_wm"):
            with self.app.test_client() as non_admin:
                lr = non_admin.post("/api/auth/login", json={"user_name": uname, "password": "PassUser123"})
                self.assertEqual(lr.status_code, 200)
                self.assertEqual(non_admin.get("/spec-templates").status_code, 403)
                self.assertEqual(non_admin.get("/api/spec-templates").status_code, 200)
                self.assertEqual(
                    non_admin.post("/api/spec-templates", json={"label_fa": "X", "label_en": "X"}).status_code,
                    403,
                )
                self.assertEqual(non_admin.put("/api/spec-templates/1", json={}).status_code, 403)
                self.assertEqual(non_admin.delete("/api/spec-templates/1").status_code, 403)

        admin_page = self.client.get("/spec-templates")
        self.assertEqual(admin_page.status_code, 200)
        self.assertIn("tpl-fields-tbody", admin_page.get_data(as_text=True))
        spec_tpl_js = self.client.get("/static/js/pages/spec_templates.js").get_data(as_text=True)
        self.assertIn("/api/spec-templates", spec_tpl_js)

        # 2) Admin creates Ball Bearing ('بلبرینگ') template with cross-field validation rule
        bearing_payload = {
            "label_fa": "بلبرینگ",
            "label_en": "Ball Bearing",
            "sheet_name": "Ball Bearings",
            "root_category": "Mechanical",
            "default_subcategory": "بلبرینگ",
            "auto_create_category": True,
            "fields": [
                {"name": "model_code", "label_fa": "کد بلبرینگ", "label_en": "Model Code", "kind": "text", "required": True},
                {"name": "inner_diameter", "label_fa": "قطر داخلی", "label_en": "Inner Diameter", "kind": "number", "unit": "mm", "required": True},
                {"name": "outer_diameter", "label_fa": "قطر خارجی", "label_en": "Outer Diameter", "kind": "number", "unit": "mm", "required": True},
                {"name": "width", "label_fa": "عرض", "label_en": "Width", "kind": "number", "unit": "mm", "required": True},
                {"name": "seal_type", "label_fa": "نوع آب‌بند", "label_en": "Seal Type", "kind": "enum", "required": False, "options": ["Open", "ZZ", "2RS"]},
                {"name": "material", "label_fa": "جنس", "label_en": "Material", "kind": "enum", "required": False, "options": ["کروم استیل", "استیل ضدزنگ", "سرامیک"]},
            ],
            "validation_rules": [
                {"type": "gt", "left": "outer_diameter", "right": "inner_diameter"},
            ],
        }
        create_tpl_resp = self.client.post("/api/spec-templates", json=bearing_payload)
        self.assertEqual(create_tpl_resp.status_code, 201, create_tpl_resp.get_data(as_text=True))
        tpl_data = create_tpl_resp.get_json()
        tpl = tpl_data["template"]
        tpl_id = tpl["id"]
        self.assertEqual(tpl["type_key"], "dyn_ball_bearing")
        self.assertEqual(tpl["sheet_name"], "Ball Bearings")
        self.assertIsNotNone(tpl_data["created_category"])

        # Auto-created category is bound to dyn_ball_bearing and public schema exposes it immediately
        bearing_cat = self._get_category_by_path("Mechanical > بلبرینگ")
        self.assertEqual(bearing_cat["spec_type"], "dyn_ball_bearing")

        schema = self.client.get("/api/items/spec-schema").get_json()
        self.assertIn("dyn_ball_bearing", schema["order"])
        dyn_schema = schema["types"]["dyn_ball_bearing"]
        self.assertTrue(dyn_schema["is_dynamic"])
        self.assertEqual(dyn_schema["validation_rules"], [{"type": "gt", "left": "outer_diameter", "right": "inner_diameter"}])

        # 3) Create Ball Bearing item + reject invalid rule/enum
        bad_od = self.client.post(
            "/api/items",
            json={
                "item_code": "BRG-BAD-DIM",
                "category_id": bearing_cat["id"],
                "location": "B-01",
                "specs": {
                    "model_code": "608-BAD",
                    "inner_diameter": 10,
                    "outer_diameter": 10,
                    "width": 7,
                    "seal_type": "2RS",
                },
            },
        )
        self.assertEqual(bad_od.status_code, 400)
        self.assertIn("strictly greater than", bad_od.get_json()["error"])

        bad_enum = self.client.post(
            "/api/items",
            json={
                "item_code": "BRG-BAD-ENUM",
                "category_id": bearing_cat["id"],
                "location": "B-01",
                "specs": {
                    "model_code": "608-BAD",
                    "inner_diameter": 8,
                    "outer_diameter": 22,
                    "width": 7,
                    "seal_type": "INVALID_SEAL",
                },
            },
        )
        self.assertEqual(bad_enum.status_code, 400)

        ok_brg = self.client.post(
            "/api/items",
            json={
                "item_code": "BRG-608-2RS",
                "category_id": bearing_cat["id"],
                "location": "B-02",
                "specs": {
                    "model_code": "608-2RS",
                    "inner_diameter": 8,
                    "outer_diameter": 22,
                    "width": 7,
                    "seal_type": "2RS",
                    "material": "کروم استیل",
                },
            },
        )
        self.assertEqual(ok_brg.status_code, 201, ok_brg.get_data(as_text=True))
        brg_item = ok_brg.get_json()["item"]
        self.assertEqual(brg_item["item_type"], "dyn_ball_bearing")
        self.assertEqual(brg_item["item_type_label_fa"], "بلبرینگ")
        for token in ("608-2RS", "8 mm", "22 mm", "7 mm", "2RS", "کروم استیل"):
            self.assertIn(token, brg_item["spec_summary"])

        # 4) Dynamic search & numeric/enum range filters (both via item_type and via category_id)
        s_code = self.client.get("/api/items?search=608-2RS").get_json()["items"]
        self.assertEqual([i["item_code"] for i in s_code], ["BRG-608-2RS"])

        f_hit = self.client.get(
            "/api/items?item_type=dyn_ball_bearing&dyn_min_inner_diameter=7&dyn_max_inner_diameter=10&dyn_f_seal_type=2RS"
        ).get_json()
        self.assertEqual([i["item_code"] for i in f_hit["items"]], ["BRG-608-2RS"])

        f_cat_hit = self.client.get(
            f"/api/items?category_id={bearing_cat['id']}&dyn_min_outer_diameter=20&dyn_max_outer_diameter=25"
        ).get_json()
        self.assertEqual([i["item_code"] for i in f_cat_hit["items"]], ["BRG-608-2RS"])

        f_miss = self.client.get(
            "/api/items?item_type=dyn_ball_bearing&dyn_min_inner_diameter=15"
        ).get_json()
        self.assertEqual(f_miss["total"], 0)

        # 5) Excel template download, import (1 valid + 1 invalid), and export worksheet
        tpl_xlsx = self.client.get("/api/import/template/dyn_ball_bearing")
        self.assertEqual(tpl_xlsx.status_code, 200)
        wb_tpl = load_workbook(BytesIO(tpl_xlsx.data))
        self.assertIn("Field Guide", wb_tpl.sheetnames)
        tpl_headers = [c.value for c in wb_tpl.active[1]]
        for expected_h in ("model_code", "inner_diameter", "outer_diameter", "width", "seal_type", "material"):
            self.assertIn(expected_h, tpl_headers)

        brg_imp_xlsx = _make_xlsx_bytes(
            ["item_code", "model_code", "inner_diameter", "outer_diameter", "width", "seal_type", "material", "location", "quantity", "price"],
            [
                ["BRG-6202-ZZ", "6202-ZZ", 15, 35, 11, "ZZ", "استیل ضدزنگ", "B-03", 25, 95000],
                ["BRG-IMP-BAD", "6200-ERR", 30, 10, 9, "Open", "کروم استیل", "B-04", 5, 50000],
            ],
        )
        conf_brg = self._upload_and_import_type("dyn_ball_bearing", brg_imp_xlsx, "ball_bearings.xlsx")
        self.assertEqual(conf_brg["summary"]["created_items"], 1, conf_brg)
        self.assertEqual(conf_brg["summary"]["failed_rows"], 1, conf_brg)

        exp_all = self.client.get("/api/export/inventory")
        self.assertEqual(exp_all.status_code, 200)
        wb_exp = load_workbook(BytesIO(exp_all.data))
        self.assertIn("Ball Bearings", wb_exp.sheetnames)
        brg_headers = [c.value for c in wb_exp["Ball Bearings"][1]]
        for h in ("Model Code", "Inner Diameter (mm)", "Outer Diameter (mm)", "Width (mm)", "Seal Type", "Material"):
            self.assertIn(h, brg_headers)

        # 6) Transactions & Dashboard include dynamic Ball Bearing item
        self.assertEqual(
            self.client.post(
                "/api/transactions",
                json={"item_id": brg_item["id"], "transaction_type": "PURCHASE_IN", "quantity": 12, "price": 45000},
            ).status_code,
            201,
        )
        self.assertEqual(
            self.client.post(
                "/api/transactions",
                json={"item_id": brg_item["id"], "transaction_type": "OUT", "quantity": 2},
            ).status_code,
            201,
        )
        tx_res = self.client.get(f"/api/transactions?item_id={brg_item['id']}").get_json()
        self.assertEqual(tx_res["total"], 2)
        self.assertEqual(tx_res["transactions"][0]["item_type"], "dyn_ball_bearing")
        dash = self.client.get("/api/dashboard/summary").get_json()
        self.assertEqual(dash["recent_movements"][0]["item_type"], "dyn_ball_bearing")

        # 7) PostgreSQL triggers reject cross-table insert and in-use template deletion
        db = self.app.extensions["db"]
        with db.connection() as conn:
            with conn.cursor() as cur:
                with self.assertRaises(psycopg2.errors.RaiseException):
                    cur.execute(
                        "INSERT INTO screw (item_id, diameter, length) VALUES (%s, 4, 12);",
                        (brg_item["id"],),
                    )
                conn.rollback()
                with self.assertRaises(psycopg2.errors.RaiseException):
                    cur.execute("DELETE FROM spec_template WHERE id = %s;", (tpl_id,))
                conn.rollback()

        self.assertEqual(self.client.delete(f"/api/spec-templates/{tpl_id}").status_code, 409)

        # 8) Safe in-use template editing guardrails
        # Adding optional field 'brand' + new enum option '2RZ' succeeds
        ok_upd_payload = dict(bearing_payload)
        ok_upd_payload["fields"] = [
            *bearing_payload["fields"][:4],
            {"name": "seal_type", "label_fa": "نوع آب‌بند", "label_en": "Seal Type", "kind": "enum", "required": False, "options": ["Open", "ZZ", "2RS", "2RZ"]},
            bearing_payload["fields"][5],
            {"name": "brand", "label_fa": "برند", "label_en": "Brand", "kind": "text", "required": False},
        ]
        ok_upd = self.client.put(f"/api/spec-templates/{tpl_id}", json=ok_upd_payload)
        self.assertEqual(ok_upd.status_code, 200, ok_upd.get_data(as_text=True))

        # Removing 'width' fails (409)
        bad_drop_field = dict(ok_upd_payload)
        bad_drop_field["fields"] = [f for f in ok_upd_payload["fields"] if f["name"] != "width"]
        bad_drop_field["validation_rules"] = []
        self.assertEqual(self.client.put(f"/api/spec-templates/{tpl_id}", json=bad_drop_field).status_code, 409)

        # Changing 'width' kind number -> text fails (409)
        bad_retype = dict(ok_upd_payload)
        bad_retype["fields"] = [
            ({**f, "kind": "text", "unit": None} if f["name"] == "width" else f)
            for f in ok_upd_payload["fields"]
        ]
        bad_retype["validation_rules"] = [{"type": "gt", "left": "outer_diameter", "right": "inner_diameter"}]
        self.assertEqual(self.client.put(f"/api/spec-templates/{tpl_id}", json=bad_retype).status_code, 409)

        # Removing in-use enum option '2RS' fails (409)
        bad_drop_opt = dict(ok_upd_payload)
        bad_drop_opt["fields"] = [
            ({**f, "options": ["Open", "ZZ"]} if f["name"] == "seal_type" else f)
            for f in ok_upd_payload["fields"]
        ]
        self.assertEqual(self.client.put(f"/api/spec-templates/{tpl_id}", json=bad_drop_opt).status_code, 409)

        # 9) Creating and deleting an unused dynamic template succeeds cleanly
        unused_resp = self.client.post(
            "/api/spec-templates",
            json={
                "label_fa": "تسمه تایم",
                "label_en": "Timing Belt",
                "auto_create_category": False,
                "fields": [
                    {"name": "pitch", "label_fa": "گام", "label_en": "Pitch", "kind": "number", "unit": "mm", "required": True},
                ],
            },
        )
        self.assertEqual(unused_resp.status_code, 201)
        unused_id = unused_resp.get_json()["template"]["id"]
        self.assertEqual(self.client.delete(f"/api/spec-templates/{unused_id}").status_code, 200)
        self.assertNotIn("dyn_timing_belt", self.client.get("/api/items/spec-schema").get_json()["order"])


if __name__ == "__main__":
    unittest.main()
