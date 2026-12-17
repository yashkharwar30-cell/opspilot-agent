import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).parent / "opspilot.db"


def get_db_path() -> Path:
    env_path = os.getenv("OPSPILOT_DB_PATH")
    return Path(env_path) if env_path else DEFAULT_DB_PATH


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(get_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _iso_days_ago(days: int) -> str:
    dt = datetime.now(timezone.utc) - timedelta(days=days)
    return dt.replace(microsecond=0).isoformat()


def init_db(reset: bool = False) -> None:
    conn = get_connection()
    try:
        cur = conn.cursor()
        if reset:
            cur.executescript(
                """
                DROP TABLE IF EXISTS messages;
                DROP TABLE IF EXISTS escalations;
                DROP TABLE IF EXISTS orders;
                """
            )

        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                customer_name TEXT NOT NULL,
                customer_email TEXT NOT NULL,
                item_name TEXT NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL,
                shipping_address TEXT NOT NULL,
                placed_at TEXT NOT NULL,
                delivered_at TEXT,
                is_final_sale INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS escalations (
                ticket_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL,
                reason TEXT NOT NULL,
                proposed_action TEXT NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                resolved_at TEXT
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )

        existing_count = cur.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        if existing_count == 0:
            seed_orders = [
                # #1042: Primary demo order (Alex Rivera, >$100, delivered, return-eligible)
                (
                    "1042",
                    "Alex Rivera",
                    "alex@example.com",
                    "Technical Shell Jacket (Size L)",
                    240.00,
                    "delivered",
                    "742 Evergreen Terrace, Seattle, WA 98101",
                    _iso_days_ago(7),
                    _iso_days_ago(5),
                    0,
                ),
                # #1041: Shipped order (address update must be blocked)
                (
                    "1041",
                    "Alex Rivera",
                    "alex@example.com",
                    "Merino Knit Polo",
                    95.00,
                    "shipped",
                    "742 Evergreen Terrace, Seattle, WA 98101",
                    _iso_days_ago(3),
                    None,
                    0,
                ),
                # #1040: Under $100, delivered, eligible for auto-refund
                (
                    "1040",
                    "Alex Rivera",
                    "alex@example.com",
                    "Structured Canvas Tote",
                    48.00,
                    "delivered",
                    "742 Evergreen Terrace, Seattle, WA 98101",
                    _iso_days_ago(6),
                    _iso_days_ago(4),
                    0,
                ),
                # #1039: Under $100, delivered, eligible for auto-refund
                (
                    "1039",
                    "Maya Lin",
                    "maya@example.com",
                    "Everyday Cotton Tee",
                    38.00,
                    "delivered",
                    "118 Mercer St, New York, NY 10012",
                    _iso_days_ago(12),
                    _iso_days_ago(10),
                    0,
                ),
                # #1038: Under $100, delivered, eligible for auto-refund
                (
                    "1038",
                    "Jordan Patel",
                    "jordan@example.com",
                    "Ceramic Pour-Over Kettle",
                    85.00,
                    "delivered",
                    "405 Valencia St, San Francisco, CA 94103",
                    _iso_days_ago(16),
                    _iso_days_ago(14),
                    0,
                ),
                # #1037: Under $100, delivered, eligible for auto-refund
                (
                    "1037",
                    "Elena Rostova",
                    "elena@example.com",
                    "Lightweight Running Shorts",
                    64.00,
                    "delivered",
                    "89 Newbury St, Boston, MA 02116",
                    _iso_days_ago(4),
                    _iso_days_ago(2),
                    0,
                ),
                # #1036: > $100, delivered, eligible -> requires escalation
                (
                    "1036",
                    "Marcus Vance",
                    "marcus@example.com",
                    "Merino Wool Overcoat",
                    320.00,
                    "delivered",
                    "210 Oak Ave, Chicago, IL 60611",
                    _iso_days_ago(9),
                    _iso_days_ago(6),
                    0,
                ),
                # #1035: > $100, delivered, eligible -> requires escalation
                (
                    "1035",
                    "Priya Nair",
                    "priya@example.com",
                    "Leather Weekender Bag",
                    185.00,
                    "delivered",
                    "55 Congress Ave, Austin, TX 78701",
                    _iso_days_ago(11),
                    _iso_days_ago(8),
                    0,
                ),
                # #1034: > $100, delivered, eligible -> requires escalation
                (
                    "1034",
                    "Liam O'Connor",
                    "liam@example.com",
                    "Noise-Canceling Headphones",
                    299.00,
                    "delivered",
                    "301 Pine St, Portland, OR 97204",
                    _iso_days_ago(15),
                    _iso_days_ago(12),
                    0,
                ),
                # #1033: > $100, delivered, eligible -> requires escalation
                (
                    "1033",
                    "Sofia Chen",
                    "sofia@example.com",
                    "Cashmere Crewneck",
                    150.00,
                    "delivered",
                    "910 Peachtree St, Atlanta, GA 30309",
                    _iso_days_ago(10),
                    _iso_days_ago(7),
                    0,
                ),
                # #1032: Expired >30-day return window (> $100)
                (
                    "1032",
                    "Noah Kim",
                    "noah@example.com",
                    "Selvedge Denim Jeans",
                    128.00,
                    "delivered",
                    "1420 Blake St, Denver, CO 80202",
                    _iso_days_ago(48),
                    _iso_days_ago(45),
                    0,
                ),
                # #1031: Expired >30-day return window (<= $100)
                (
                    "1031",
                    "Hannah Abbott",
                    "hannah@example.com",
                    "Linen Summer Blazer",
                    89.00,
                    "delivered",
                    "77 Broad St, Charleston, SC 29401",
                    _iso_days_ago(41),
                    _iso_days_ago(38),
                    0,
                ),
                # #1030: Final sale item (<= $100)
                (
                    "1030",
                    "Chloe Park",
                    "chloe@example.com",
                    "Archive Sample Sneakers",
                    75.00,
                    "delivered",
                    "620 Abbot Kinney Blvd, Venice, CA 90291",
                    _iso_days_ago(7),
                    _iso_days_ago(5),
                    1,
                ),
                # #1029: Final sale item (> $100)
                (
                    "1029",
                    "Ethan Brooks",
                    "ethan@example.com",
                    "Archive Silk Scarf",
                    115.00,
                    "delivered",
                    "1500 Market St, Philadelphia, PA 19102",
                    _iso_days_ago(5),
                    _iso_days_ago(3),
                    1,
                ),
                # #1028: Processing order (address update allowed)
                (
                    "1028",
                    "Olivia Grant",
                    "olivia@example.com",
                    "Minimalist Desk Lamp",
                    110.00,
                    "processing",
                    "250 Park Ave S, New York, NY 10003",
                    _iso_days_ago(1),
                    None,
                    0,
                ),
            ]

            cur.executemany(
                """
                INSERT INTO orders (
                    order_id, customer_name, customer_email, item_name,
                    amount, status, shipping_address, placed_at, delivered_at, is_final_sale
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                seed_orders,
            )

            # Seed initial pending escalation for Order #1042 to match the initial UI state
            cur.execute(
                """
                INSERT INTO escalations (
                    ticket_id, order_id, reason, proposed_action, amount, status, created_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "ESC-1042",
                    "1042",
                    "Refund exceeds $100.00 auto-refund limit",
                    "Issue $240.00 refund for Technical Shell Jacket (Size L)",
                    240.00,
                    "pending",
                    _iso_days_ago(0),
                    None,
                ),
            )

        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    init_db(reset=True)
    print(f"Database initialized at {get_db_path()}")
