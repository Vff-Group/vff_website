-- Branch-wise prices, billing types, and public order/booking IDs.
-- Safe to run more than once (IF NOT EXISTS / WHERE NOT EXISTS).
--
--   psql -U <user> -d <database> -f sql/2026-12-22_branch_billing_schema.sql
--
-- The dashboard also applies this on first login via ensure_schema().
-- Running this file is still recommended so production is updated without
-- waiting for a login.

BEGIN;

CREATE TABLE IF NOT EXISTS vff.laundry_schema_meta (
    meta_key varchar PRIMARY KEY,
    meta_value varchar
);

ALTER TABLE vff.laundry_categorytbl
    ADD COLUMN IF NOT EXISTS billing_type varchar DEFAULT 'Kg';

ALTER TABLE vff.branchtbl
    ADD COLUMN IF NOT EXISTS branch_code varchar;

ALTER TABLE vff.laundry_ordertbl
    ADD COLUMN IF NOT EXISTS public_order_id varchar;

ALTER TABLE vff.laundry_ordertbl
    ADD COLUMN IF NOT EXISTS branch_order_no integer;

ALTER TABLE vff.laundry_order_bookingtbl
    ADD COLUMN IF NOT EXISTS public_booking_id varchar;

ALTER TABLE vff.laundry_order_bookingtbl
    ADD COLUMN IF NOT EXISTS branch_booking_no integer;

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
);

CREATE UNIQUE INDEX IF NOT EXISTS laundry_cat_branch_price_uniq
    ON vff.laundry_category_branch_pricetbl (catid, branch_id);

CREATE TABLE IF NOT EXISTS vff.laundry_sub_category_branch_pricetbl (
    priceid serial PRIMARY KEY,
    subcatid integer NOT NULL,
    branch_id varchar NOT NULL,
    cost varchar,
    type varchar
);

CREATE UNIQUE INDEX IF NOT EXISTS laundry_subcat_branch_price_uniq
    ON vff.laundry_sub_category_branch_pricetbl (subcatid, branch_id);

CREATE TABLE IF NOT EXISTS vff.laundry_branch_sequencetbl (
    branch_id varchar PRIMARY KEY,
    last_order_no integer DEFAULT 0,
    last_booking_no integer DEFAULT 0
);

CREATE UNIQUE INDEX IF NOT EXISTS laundry_public_order_id_uniq
    ON vff.laundry_ordertbl (public_order_id)
    WHERE public_order_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS laundry_public_booking_id_uniq
    ON vff.laundry_order_bookingtbl (public_booking_id)
    WHERE public_booking_id IS NOT NULL;

-- Default every category to Kg, then piece-priced items, then Wash and Fold = Both.
UPDATE vff.laundry_categorytbl
SET billing_type = 'Kg'
WHERE billing_type IS NULL OR TRIM(billing_type) = '';

UPDATE vff.laundry_categorytbl
SET billing_type = 'Piece'
WHERE LOWER(COALESCE(regular_price_type, '')) = 'piece';

UPDATE vff.laundry_categorytbl
SET billing_type = 'Both'
WHERE UPPER(category_name) LIKE '%WASH AND FOLD%'
   OR UPPER(category_name) LIKE '%WASH & FOLD%';

-- Branch codes from branch names (initials if multiple words, else first 3 letters).
DO $$
DECLARE
    r RECORD;
    words TEXT[];
    base TEXT;
    code TEXT;
    used TEXT[] := ARRAY[]::TEXT[];
BEGIN
    SELECT COALESCE(ARRAY_AGG(UPPER(branch_code)), ARRAY[]::TEXT[])
    INTO used
    FROM vff.branchtbl
    WHERE branch_code IS NOT NULL AND TRIM(branch_code) <> '';

    FOR r IN
        SELECT branchid, branch_name, branch_code
        FROM vff.branchtbl
    LOOP
        IF r.branch_code IS NOT NULL AND TRIM(r.branch_code) <> '' THEN
            CONTINUE;
        END IF;

        SELECT COALESCE(ARRAY_AGG(m[1]), ARRAY[]::TEXT[])
        INTO words
        FROM regexp_matches(COALESCE(r.branch_name, ''), '[A-Za-z0-9]+', 'g') AS m;

        IF COALESCE(array_length(words, 1), 0) >= 2 THEN
            SELECT UPPER(LEFT(string_agg(LEFT(w, 1), ''), 4))
            INTO base
            FROM unnest(words) AS w;
        ELSIF COALESCE(array_length(words, 1), 0) = 1 THEN
            base := UPPER(LEFT(words[1], 3));
        ELSE
            base := 'BR';
        END IF;

        code := base;
        IF code = ANY (used) THEN
            code := LEFT(base || r.branchid::text, 8);
        END IF;

        used := used || UPPER(code);

        UPDATE vff.branchtbl
        SET branch_code = code
        WHERE CAST(branchid AS TEXT) = CAST(r.branchid AS TEXT);
    END LOOP;
END $$;

-- Copy current category prices onto every branch (skip rows that already exist).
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
    SELECT 1
    FROM vff.laundry_category_branch_pricetbl p
    WHERE p.catid = c.catid
      AND CAST(p.branch_id AS TEXT) = CAST(b.branchid AS TEXT)
);

-- Copy current subcategory prices onto every branch.
INSERT INTO vff.laundry_sub_category_branch_pricetbl
    (subcatid, branch_id, cost, type)
SELECT s.subcatid, CAST(b.branchid AS TEXT), CAST(s.cost AS TEXT), CAST(s.type AS TEXT)
FROM vff.laundry_sub_categorytbl s
CROSS JOIN vff.branchtbl b
WHERE NOT EXISTS (
    SELECT 1
    FROM vff.laundry_sub_category_branch_pricetbl p
    WHERE p.subcatid = s.subcatid
      AND CAST(p.branch_id AS TEXT) = CAST(b.branchid AS TEXT)
);

INSERT INTO vff.laundry_schema_meta (meta_key, meta_value)
VALUES
    ('billing_type_seeded', '1'),
    ('branch_codes_seeded', '1'),
    ('branch_prices_seeded', '1')
ON CONFLICT (meta_key) DO NOTHING;

COMMIT;

-- Verify
SELECT 'laundry_categorytbl.billing_type' AS change,
       COUNT(*) FILTER (WHERE billing_type IS NOT NULL) AS rows_with_value
FROM vff.laundry_categorytbl
UNION ALL
SELECT 'branchtbl.branch_code',
       COUNT(*) FILTER (WHERE branch_code IS NOT NULL AND TRIM(branch_code) <> '')
FROM vff.branchtbl
UNION ALL
SELECT 'laundry_category_branch_pricetbl', COUNT(*)
FROM vff.laundry_category_branch_pricetbl
UNION ALL
SELECT 'laundry_sub_category_branch_pricetbl', COUNT(*)
FROM vff.laundry_sub_category_branch_pricetbl
UNION ALL
SELECT 'laundry_branch_sequencetbl', COUNT(*)
FROM vff.laundry_branch_sequencetbl;
