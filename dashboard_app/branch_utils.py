"""
Branch-wise prices, customer visibility, and public order/booking IDs.

Schema changes are applied once per process via ensure_schema().
"""
import re
import threading
import time

from django.db import connection

_schema_lock = threading.Lock()
_schema_ready = False

SIX_MONTHS_SECONDS = 183 * 24 * 60 * 60


def sql_escape(value):
    if value is None:
        return ""
    return str(value).replace("'", "''")


def session_branch_id(request):
    branch_id = request.session.get("branchid") if request else None
    if branch_id in (None, "", "None", "-1"):
        return ""
    return str(branch_id)


def display_id(public_id, numeric_id):
    if public_id not in (None, "", "None"):
        return public_id
    return numeric_id


def lookup_public_order_id(order_id):
    if not order_id:
        return order_id
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT public_order_id FROM vff.laundry_ordertbl WHERE CAST(orderid AS TEXT)=%s",
                [str(order_id)],
            )
            row = cursor.fetchone()
        return display_id(row[0] if row else None, order_id)
    except Exception as exc:
        print(f"lookup_public_order_id: {exc}")
        return order_id


def lookup_public_booking_id(booking_id):
    if not booking_id:
        return booking_id
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT public_booking_id FROM vff.laundry_order_bookingtbl WHERE CAST(bookingid AS TEXT)=%s",
                [str(booking_id)],
            )
            row = cursor.fetchone()
        return display_id(row[0] if row else None, booking_id)
    except Exception as exc:
        print(f"lookup_public_booking_id: {exc}")
        return booking_id


def ensure_schema():
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        try:
            _apply_schema()
            _schema_ready = True
        except Exception as exc:
            print(f"ensure_schema failed: {exc}")
            raise


def _apply_schema():
    statements = [
        """
        CREATE TABLE IF NOT EXISTS vff.laundry_schema_meta (
            meta_key varchar PRIMARY KEY,
            meta_value varchar
        )
        """,
        """
        ALTER TABLE vff.laundry_categorytbl
        ADD COLUMN IF NOT EXISTS billing_type varchar DEFAULT 'Kg'
        """,
        """
        ALTER TABLE vff.branchtbl
        ADD COLUMN IF NOT EXISTS branch_code varchar
        """,
        """
        ALTER TABLE vff.laundry_ordertbl
        ADD COLUMN IF NOT EXISTS public_order_id varchar
        """,
        """
        ALTER TABLE vff.laundry_ordertbl
        ADD COLUMN IF NOT EXISTS branch_order_no integer
        """,
        """
        ALTER TABLE vff.laundry_order_bookingtbl
        ADD COLUMN IF NOT EXISTS public_booking_id varchar
        """,
        """
        ALTER TABLE vff.laundry_order_bookingtbl
        ADD COLUMN IF NOT EXISTS branch_booking_no integer
        """,
        """
        CREATE TABLE IF NOT EXISTS vff.laundry_category_branch_pricetbl (
            priceid serial PRIMARY KEY,
            catid integer NOT NULL,
            branch_id varchar NOT NULL,
            regular_price varchar,
            regular_price_type varchar,
            express_price varchar,
            express_price_type varchar,
            offer_price varchar,
            offer_price_type varchar
        )
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS laundry_cat_branch_price_uniq
        ON vff.laundry_category_branch_pricetbl (catid, branch_id)
        """,
        """
        CREATE TABLE IF NOT EXISTS vff.laundry_sub_category_branch_pricetbl (
            priceid serial PRIMARY KEY,
            subcatid integer NOT NULL,
            branch_id varchar NOT NULL,
            cost varchar,
            type varchar
        )
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS laundry_subcat_branch_price_uniq
        ON vff.laundry_sub_category_branch_pricetbl (subcatid, branch_id)
        """,
        """
        CREATE TABLE IF NOT EXISTS vff.laundry_branch_sequencetbl (
            branch_id varchar PRIMARY KEY,
            last_order_no integer DEFAULT 0,
            last_booking_no integer DEFAULT 0
        )
        """,
    ]
    with connection.cursor() as cursor:
        for statement in statements:
            cursor.execute(statement)
        connection.commit()
        for optional in (
            """
            CREATE UNIQUE INDEX IF NOT EXISTS laundry_public_order_id_uniq
            ON vff.laundry_ordertbl (public_order_id)
            WHERE public_order_id IS NOT NULL
            """,
            """
            CREATE UNIQUE INDEX IF NOT EXISTS laundry_public_booking_id_uniq
            ON vff.laundry_order_bookingtbl (public_booking_id)
            WHERE public_booking_id IS NOT NULL
            """,
        ):
            try:
                cursor.execute(optional)
                connection.commit()
            except Exception as idx_err:
                print(f"optional index skipped: {idx_err}")
                connection.rollback()

    _seed_once("billing_type_seeded", _seed_billing_types)
    _seed_once("branch_codes_seeded", _seed_branch_codes)
    _seed_once("branch_prices_seeded", _seed_branch_prices)


def _seed_once(key, fn):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT meta_value FROM vff.laundry_schema_meta WHERE meta_key=%s",
            [key],
        )
        row = cursor.fetchone()
        if row:
            return
        fn(cursor)
        cursor.execute(
            "INSERT INTO vff.laundry_schema_meta(meta_key, meta_value) VALUES (%s, %s)",
            [key, "1"],
        )
        connection.commit()


def _seed_billing_types(cursor):
    cursor.execute(
        """
        UPDATE vff.laundry_categorytbl
        SET billing_type = 'Kg'
        WHERE billing_type IS NULL OR TRIM(billing_type) = ''
        """
    )
    cursor.execute(
        """
        UPDATE vff.laundry_categorytbl
        SET billing_type = 'Piece'
        WHERE LOWER(COALESCE(regular_price_type, '')) = 'piece'
        """
    )
    cursor.execute(
        """
        UPDATE vff.laundry_categorytbl
        SET billing_type = 'Both'
        WHERE UPPER(category_name) LIKE %s
           OR UPPER(category_name) LIKE %s
        """,
        ["%WASH AND FOLD%", "%WASH & FOLD%"],
    )


def _seed_branch_codes(cursor):
    cursor.execute("SELECT branchid, branch_name, branch_code FROM vff.branchtbl")
    rows = cursor.fetchall() or []
    used = set()
    for branch_id, branch_name, existing in rows:
        if existing:
            used.add(str(existing).upper())
            continue
        code = _make_branch_code(branch_name, branch_id, used)
        used.add(code)
        cursor.execute(
            "UPDATE vff.branchtbl SET branch_code=%s WHERE CAST(branchid AS TEXT)=%s",
            [code, str(branch_id)],
        )


def _make_branch_code(branch_name, branch_id, used):
    words = re.findall(r"[A-Za-z0-9]+", str(branch_name or ""))
    if len(words) >= 2:
        base = "".join(w[0] for w in words)[:4].upper()
    elif words:
        base = words[0][:3].upper()
    else:
        base = "BR"
    code = base
    if code in used:
        code = f"{base}{branch_id}"
    return code[:8]


def _seed_branch_prices(cursor):
    cursor.execute(
        """
        INSERT INTO vff.laundry_category_branch_pricetbl
            (catid, branch_id, regular_price, regular_price_type,
             express_price, express_price_type, offer_price, offer_price_type)
        SELECT c.catid, CAST(b.branchid AS TEXT),
               CAST(c.regular_price AS TEXT), CAST(c.regular_price_type AS TEXT),
               CAST(c.express_price AS TEXT), CAST(c.express_price_type AS TEXT),
               CAST(c.offer_price AS TEXT), CAST(c.offer_price_type AS TEXT)
        FROM vff.laundry_categorytbl c
        CROSS JOIN vff.branchtbl b
        WHERE NOT EXISTS (
            SELECT 1 FROM vff.laundry_category_branch_pricetbl p
            WHERE p.catid = c.catid
              AND CAST(p.branch_id AS TEXT) = CAST(b.branchid AS TEXT)
        )
        """
    )
    cursor.execute(
        """
        INSERT INTO vff.laundry_sub_category_branch_pricetbl
            (subcatid, branch_id, cost, type)
        SELECT s.subcatid, CAST(b.branchid AS TEXT), CAST(s.cost AS TEXT), CAST(s.type AS TEXT)
        FROM vff.laundry_sub_categorytbl s
        CROSS JOIN vff.branchtbl b
        WHERE NOT EXISTS (
            SELECT 1 FROM vff.laundry_sub_category_branch_pricetbl p
            WHERE p.subcatid = s.subcatid
              AND CAST(p.branch_id AS TEXT) = CAST(b.branchid AS TEXT)
        )
        """
    )


def get_branch_code(branch_id):
    if not branch_id:
        return "GEN"
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT branch_code, branch_name FROM vff.branchtbl WHERE CAST(branchid AS TEXT)=%s",
            [str(branch_id)],
        )
        row = cursor.fetchone()
    if not row:
        return f"B{branch_id}"
    code, name = row[0], row[1]
    if code:
        return str(code).upper()
    return _make_branch_code(name, branch_id, set())


def _next_sequence(branch_id, column):
    bid = str(branch_id or "0")
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO vff.laundry_branch_sequencetbl (branch_id, last_order_no, last_booking_no)
            VALUES (%s, 0, 0)
            ON CONFLICT (branch_id) DO NOTHING
            """,
            [bid],
        )
        cursor.execute(
            f"""
            UPDATE vff.laundry_branch_sequencetbl
            SET {column} = {column} + 1
            WHERE branch_id = %s
            RETURNING {column}
            """,
            [bid],
        )
        row = cursor.fetchone()
        connection.commit()
    return int(row[0]) if row else 1


def assign_public_booking_id(booking_id, branch_id):
    seq = _next_sequence(branch_id, "last_booking_no")
    public_id = f"{get_branch_code(branch_id)}-B{seq}"
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE vff.laundry_order_bookingtbl
            SET public_booking_id=%s, branch_booking_no=%s, branch_id=%s
            WHERE bookingid=%s
            """,
            [public_id, seq, str(branch_id), str(booking_id)],
        )
        connection.commit()
    return public_id, seq


def assign_public_order_id(order_id, branch_id):
    seq = _next_sequence(branch_id, "last_order_no")
    public_id = f"{get_branch_code(branch_id)}-{seq}"
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE vff.laundry_ordertbl
            SET public_order_id=%s, branch_order_no=%s
            WHERE orderid=%s
            """,
            [public_id, seq, str(order_id)],
        )
        connection.commit()
    return public_id, seq


def customer_visibility_sql(branch_id, customer_alias="laundry_customertbl", user_alias="usertbl"):
    """
    This branch's customers, unassigned legacy customers, and anyone created
    in the last 6 months (shared across branches).
    """
    bid = sql_escape(branch_id)
    cutoff = int(time.time()) - SIX_MONTHS_SECONDS
    return (
        f"("
        f" CAST({customer_alias}.branchid AS TEXT) = '{bid}'"
        f" OR {customer_alias}.branchid IS NULL"
        f" OR CAST({customer_alias}.branchid AS TEXT) IN ('', '-1', '0', 'None')"
        f" OR COALESCE({user_alias}.epoch, 0) >= {cutoff}"
        f")"
    )


def category_list_sql(branch_id, include_min_hours=True):
    bid = sql_escape(branch_id)
    min_hours = ", c.min_hours" if include_min_hours else ""
    join = ""
    price_cols = """
           c.regular_price,
           c.regular_price_type,
           c.express_price,
           c.express_price_type,
           c.offer_price,
           c.offer_price_type
    """
    if bid:
        join = (
            " LEFT JOIN vff.laundry_category_branch_pricetbl p"
            " ON p.catid = c.catid AND CAST(p.branch_id AS TEXT) = '%s'" % bid
        )
        price_cols = """
           COALESCE(CAST(p.regular_price AS TEXT), CAST(c.regular_price AS TEXT)) as regular_price,
           COALESCE(CAST(p.regular_price_type AS TEXT), CAST(c.regular_price_type AS TEXT)) as regular_price_type,
           COALESCE(CAST(p.express_price AS TEXT), CAST(c.express_price AS TEXT)) as express_price,
           COALESCE(CAST(p.express_price_type AS TEXT), CAST(c.express_price_type AS TEXT)) as express_price_type,
           COALESCE(CAST(p.offer_price AS TEXT), CAST(c.offer_price AS TEXT)) as offer_price,
           COALESCE(CAST(p.offer_price_type AS TEXT), CAST(c.offer_price_type AS TEXT)) as offer_price_type
        """
    return (
        "SELECT c.catid, c.category_name, c.cat_img, "
        + price_cols
        + f", c.description{min_hours}, COALESCE(c.billing_type, 'Kg') as billing_type "
        f"FROM vff.laundry_categorytbl c{join}"
    )


def subcategory_list_sql(branch_id, where_clause, extra_columns=""):
    bid = sql_escape(branch_id)
    join = ""
    cost_expr = "s.cost"
    type_expr = "s.type"
    if bid:
        join = (
            " LEFT JOIN vff.laundry_sub_category_branch_pricetbl p"
            " ON p.subcatid = s.subcatid AND CAST(p.branch_id AS TEXT) = '%s'" % bid
        )
        cost_expr = "COALESCE(CAST(p.cost AS TEXT), CAST(s.cost AS TEXT))"
        type_expr = "COALESCE(CAST(p.type AS TEXT), CAST(s.type AS TEXT))"
    extra = f", {extra_columns}" if extra_columns else ""
    return (
        f"SELECT s.sub_cat_name, s.sub_cat_img, {cost_expr} as cost, {type_expr} as type, "
        f"s.section_type, s.subcatid{extra} "
        f"FROM vff.laundry_sub_categorytbl s{join} "
        f"WHERE {where_clause}"
    )


def upsert_category_branch_prices(branch_id, catid, prices):
    if not branch_id or not catid:
        return
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO vff.laundry_category_branch_pricetbl
                (catid, branch_id, regular_price, regular_price_type,
                 express_price, express_price_type, offer_price, offer_price_type)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (catid, branch_id) DO UPDATE SET
                regular_price = EXCLUDED.regular_price,
                regular_price_type = EXCLUDED.regular_price_type,
                express_price = EXCLUDED.express_price,
                express_price_type = EXCLUDED.express_price_type,
                offer_price = EXCLUDED.offer_price,
                offer_price_type = EXCLUDED.offer_price_type
            """,
            [
                int(catid),
                str(branch_id),
                prices.get("regular_price"),
                prices.get("regular_price_type"),
                prices.get("express_price"),
                prices.get("express_price_type"),
                prices.get("offer_price"),
                prices.get("offer_price_type"),
            ],
        )
        connection.commit()


def upsert_subcategory_branch_price(branch_id, subcatid, cost, type_of):
    if not branch_id or not subcatid:
        return
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO vff.laundry_sub_category_branch_pricetbl
                (subcatid, branch_id, cost, type)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (subcatid, branch_id) DO UPDATE SET
                cost = EXCLUDED.cost,
                type = EXCLUDED.type
            """,
            [int(subcatid), str(branch_id), str(cost), str(type_of)],
        )
        connection.commit()


def admin_subcategory_query(branch_id, catid, section_type=None):
    bid = sql_escape(branch_id)
    join = ""
    cost_expr = "s.cost"
    type_expr = "s.type"
    if bid:
        join = (
            " LEFT JOIN vff.laundry_sub_category_branch_pricetbl p"
            " ON p.subcatid = s.subcatid AND CAST(p.branch_id AS TEXT) = '%s'" % bid
        )
        cost_expr = "COALESCE(CAST(p.cost AS TEXT), CAST(s.cost AS TEXT))"
        type_expr = "COALESCE(CAST(p.type AS TEXT), CAST(s.type AS TEXT))"
    section = ""
    if section_type and section_type != "All":
        section = " AND s.section_type='%s'" % sql_escape(section_type)
    return (
        f"SELECT s.subcatid, s.sub_cat_name, s.sub_cat_img, {cost_expr}, {type_expr}, "
        f"c.category_name, s.section_type "
        f"FROM vff.laundry_categorytbl c "
        f"JOIN vff.laundry_sub_categorytbl s ON c.catid = s.catid "
        f"{join} WHERE s.catid='{sql_escape(catid)}'{section} ORDER BY s.time_epoch DESC"
    )


def seed_prices_for_branch(branch_id):
    if not branch_id:
        return
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO vff.laundry_category_branch_pricetbl
                (catid, branch_id, regular_price, regular_price_type,
                 express_price, express_price_type, offer_price, offer_price_type)
            SELECT c.catid, %s,
                   CAST(c.regular_price AS TEXT), CAST(c.regular_price_type AS TEXT),
                   CAST(c.express_price AS TEXT), CAST(c.express_price_type AS TEXT),
                   CAST(c.offer_price AS TEXT), CAST(c.offer_price_type AS TEXT)
            FROM vff.laundry_categorytbl c
            WHERE NOT EXISTS (
                SELECT 1 FROM vff.laundry_category_branch_pricetbl p
                WHERE p.catid = c.catid AND CAST(p.branch_id AS TEXT) = CAST(%s AS TEXT)
            )
            """,
            [str(branch_id), str(branch_id)],
        )
        cursor.execute(
            """
            INSERT INTO vff.laundry_sub_category_branch_pricetbl
                (subcatid, branch_id, cost, type)
            SELECT s.subcatid, %s, CAST(s.cost AS TEXT), CAST(s.type AS TEXT)
            FROM vff.laundry_sub_categorytbl s
            WHERE NOT EXISTS (
                SELECT 1 FROM vff.laundry_sub_category_branch_pricetbl p
                WHERE p.subcatid = s.subcatid AND CAST(p.branch_id AS TEXT) = CAST(%s AS TEXT)
            )
            """,
            [str(branch_id), str(branch_id)],
        )
        connection.commit()


def lookup_order_id(searchid, branch_id):
    sid = sql_escape(searchid).strip()
    bid = sql_escape(branch_id)
    if not sid:
        return None
    branch_filter = ""
    if bid:
        branch_filter = f" AND CAST(branch_id AS TEXT) = '{bid}'"
    code = get_branch_code(branch_id) if bid else ""
    extras = []
    if code:
        extras.append(f"public_order_id = '{sql_escape(code)}-{sid}'")
    extra_sql = (" OR " + " OR ".join(extras)) if extras else ""
    query = (
        "SELECT orderid FROM vff.laundry_ordertbl WHERE ("
        f"CAST(orderid AS TEXT) = '{sid}' "
        f"OR public_order_id ILIKE '{sid}' "
        f"{extra_sql}"
        f"){branch_filter} ORDER BY orderid DESC LIMIT 1"
    )
    with connection.cursor() as cursor:
        cursor.execute(query)
        row = cursor.fetchone()
    return row[0] if row else None
