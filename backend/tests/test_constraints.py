"""CHECK constraints from migration 0014 (review P2: data integrity). Require
the compose `db` service: `docker compose up -d db` (auto-skipped if
unreachable)."""
import psycopg
import pytest

pytestmark = pytest.mark.db


def _insert(conn, pid, price=None, beds=None):
    conn.execute(
        "INSERT INTO listings (cl_post_id, subarea, title, url, price, beds) "
        "VALUES (%s, 'sfc', 't', %s, %s, %s)",
        (pid, f"https://cl/{pid}", price, beds),
    )


@pytest.mark.parametrize("bad_price", [0, -5])
def test_price_check_rejects_nonpositive(db, bad_price):
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert(db, 1, price=bad_price)
    db.rollback()  # constraint violation aborts the tx


def test_beds_check_rejects_negative(db):
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert(db, 2, beds=-1)
    db.rollback()


def test_price_and_beds_check_allow_null_and_valid(db):
    _insert(db, 3, price=None, beds=None)
    _insert(db, 4, price=3000, beds=0)
    db.commit()
    n = db.execute("SELECT count(*) FROM listings").fetchone()[0]
    assert n == 2
