import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

STARTING_CASH = 10_000_000  # paise
DEFAULT_DB = Path(__file__).resolve().parents[3] / "data" / "paper.sqlite3"


class Rejected(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


class Ledger:
    def __init__(self, path=None):
        self.path = Path(path or os.getenv("AXEIRO_PAPER_DB") or DEFAULT_DB)

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=4)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS wallet (id INTEGER PRIMARY KEY CHECK(id=1), cash INTEGER NOT NULL CHECK(cash>=0), realized INTEGER NOT NULL)")
            conn.execute("INSERT OR IGNORE INTO wallet VALUES (1, ?, 0)", (STARTING_CASH,))
            conn.execute("""CREATE TABLE IF NOT EXISTS positions (
                instrument_key TEXT PRIMARY KEY, symbol TEXT NOT NULL, expiry TEXT NOT NULL,
                side TEXT NOT NULL, strike REAL NOT NULL, lot_size INTEGER NOT NULL CHECK(lot_size>0),
                lots INTEGER NOT NULL CHECK(lots>0), cost INTEGER NOT NULL CHECK(cost>=0))""")
            if not any(row["name"] == "expiry_cutoff_at" for row in conn.execute("PRAGMA table_info(positions)")):
                conn.execute("ALTER TABLE positions ADD COLUMN expiry_cutoff_at TEXT")
            conn.execute("""CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY, client_order_id TEXT NOT NULL UNIQUE, instrument_key TEXT NOT NULL,
                symbol TEXT NOT NULL, side TEXT NOT NULL, lots INTEGER NOT NULL, quantity INTEGER NOT NULL,
                price INTEGER NOT NULL, realized INTEGER, executed_at TEXT NOT NULL)""")
            yield conn

    @staticmethod
    def trade(row):
        data = dict(row)
        data.pop("id")
        data["price"] /= 100
        realized = data.pop("realized")
        data["realized_pnl"] = realized / 100 if realized is not None else None
        return data

    def snapshot(self, conn):
        state = conn.execute("SELECT * FROM wallet WHERE id=1").fetchone()
        positions = []
        for row in conn.execute("SELECT * FROM positions ORDER BY expiry,symbol,instrument_key"):
            item = dict(row)
            item["quantity"] = item["lots"] * item["lot_size"]
            item["average_price"] = round(item.pop("cost") / (100 * item["quantity"]), 6)
            positions.append(item)
        return {
            "cash": state["cash"] / 100, "starting_cash": STARTING_CASH / 100,
            "realized_pnl": state["realized"] / 100, "positions": positions,
            "trades": [self.trade(row) for row in conn.execute("SELECT * FROM trades ORDER BY id DESC LIMIT 100")],
        }

    def portfolio(self):
        with self.transaction() as conn:
            return self.snapshot(conn)

    def _existing(self, conn, order):
        row = conn.execute("SELECT * FROM trades WHERE client_order_id=?", (order.client_order_id,)).fetchone()
        if row is None:
            return None
        if (row["instrument_key"], row["side"], row["lots"]) != (order.instrument_key, order.side, order.lots):
            raise Rejected("This order ID is already used for a different paper order.")
        return {"status": "filled", "trade": self.trade(row), "portfolio": self.snapshot(conn)}

    def replay(self, order):
        with self.transaction() as conn:
            return self._existing(conn, order)

    def execute(self, order, quote, price, validate):
        with self.transaction() as conn:
            replay = self._existing(conn, order)
            if replay:
                return replay
            validate()
            key = order.instrument_key
            held = conn.execute("SELECT * FROM positions WHERE instrument_key=?", (key,)).fetchone()
            if held and any(held[field] != quote[field] for field in ("lot_size", "expiry", "strike", "side")):
                raise Rejected("Contract terms changed. No paper fill was made.")
            quantity = order.lots * quote["lot_size"]
            total = quantity * price
            realized = None
            if order.side == "BUY":
                cash = conn.execute("SELECT cash FROM wallet WHERE id=1").fetchone()["cash"]
                if total > cash:
                    raise Rejected("Not enough virtual cash for this purchase.")
                conn.execute("UPDATE wallet SET cash=cash-? WHERE id=1", (total,))
                if held:
                    conn.execute("UPDATE positions SET lots=lots+?,cost=cost+? WHERE instrument_key=?", (order.lots, total, key))
                else:
                    conn.execute("INSERT INTO positions (instrument_key,symbol,expiry,side,strike,lot_size,lots,cost,expiry_cutoff_at) VALUES (?,?,?,?,?,?,?,?,?)",
                                 (key, quote["symbol"], quote["expiry"], quote["side"], quote["strike"], quote["lot_size"], order.lots, total, quote.get("expiry_cutoff_at")))
            else:
                if not held or held["lots"] < order.lots:
                    raise Rejected("You cannot sell more lots than you hold. Short selling is not supported.")
                sold_cost = held["cost"] * order.lots // held["lots"]
                realized = total - sold_cost
                conn.execute("UPDATE wallet SET cash=cash+?,realized=realized+? WHERE id=1", (total, realized))
                if held["lots"] == order.lots:
                    conn.execute("DELETE FROM positions WHERE instrument_key=?", (key,))
                else:
                    conn.execute("UPDATE positions SET lots=lots-?,cost=cost-? WHERE instrument_key=?", (order.lots, sold_cost, key))
            conn.execute("""INSERT INTO trades (client_order_id,instrument_key,symbol,side,lots,quantity,price,realized,executed_at)
                         VALUES (?,?,?,?,?,?,?,?,?)""", (order.client_order_id, key, quote["symbol"], order.side, order.lots, quantity, price, realized, datetime.now(UTC).isoformat()))
            return self._existing(conn, order)
