from __future__ import annotations

from datetime import date, datetime
from io import StringIO
import re

import pandas as pd
import plotly.express as px
import requests
import streamlit as st

st.set_page_config(page_title="Investment Tracker", page_icon="📈", layout="wide")

st.markdown(
    """
    <style>
    .stApp {
        background: linear-gradient(165deg, #fffaf0 0%, #f5efe6 35%, #d9c5ad 70%, #c0a98e 100%);
        color: #2f241b;
    }
    h1, h2, h3, h4, p, label, div, span { color: #2f241b !important; }
    div[data-testid="stMetric"] {
        background: #fff;
        border: 1px solid #b99772;
        border-left: 6px solid #3e8e41;
        padding: 14px;
        border-radius: 14px;
        box-shadow: 0 6px 18px rgba(95, 72, 50, 0.12);
    }
    .block-container { padding-top: 1rem; }
    .stButton>button, .stDownloadButton>button {
        background-color: #3e8e41;
        color: #ffffff !important;
        border: none;
        border-radius: 999px;
    }
    .stButton>button:hover, .stDownloadButton>button:hover { background-color: #2f6f32; }
    </style>
    """,
    unsafe_allow_html=True,
)

ASSET_TYPES = ["ETF", "Aktie", "Krypto"]
DEFAULT_CURRENCIES = ["EUR", "USD", "CHF"]
CANONICAL_COLS = ["date", "asset_name", "symbol", "asset_type", "side", "quantity", "price", "currency"]
CRYPTO_MAP = {
    "BTC": "bitcoin",
    "ETH": "ethereum",
    "SOL": "solana",
    "XRP": "ripple",
    "ADA": "cardano",
    "DOT": "polkadot",
}


def load_demo_transactions() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"date": "2024-01-15", "asset_name": "iShares Core MSCI World", "symbol": "EUNL.DE", "asset_type": "ETF", "side": "BUY", "quantity": 20.0, "price": 79.5, "currency": "EUR"},
            {"date": "2024-03-08", "asset_name": "Apple", "symbol": "AAPL", "asset_type": "Aktie", "side": "BUY", "quantity": 8.0, "price": 172.2, "currency": "USD"},
            {"date": "2024-05-08", "asset_name": "Apple", "symbol": "AAPL", "asset_type": "Aktie", "side": "BUY", "quantity": 4.0, "price": 185.1, "currency": "USD"},
            {"date": "2024-06-22", "asset_name": "Bitcoin", "symbol": "BTC", "asset_type": "Krypto", "side": "BUY", "quantity": 0.2, "price": 57800.0, "currency": "USD"},
            {"date": "2024-10-02", "asset_name": "Apple", "symbol": "AAPL", "asset_type": "Aktie", "side": "SELL", "quantity": 3.0, "price": 191.4, "currency": "USD"},
        ]
    )


def ensure_state() -> None:
    if "transactions" not in st.session_state:
        st.session_state.transactions = load_demo_transactions()
    if "market_prices" not in st.session_state:
        st.session_state.market_prices = {}
    if "last_price_update" not in st.session_state:
        st.session_state.last_price_update = None


def infer_asset_type(name: str, symbol: str) -> str:
    text = f"{name} {symbol}".upper()
    if any(token in text for token in ["BTC", "ETH", "SOL", "XRP", "ADA", "DOT", "CRYPTO", "COIN"]):
        return "Krypto"
    if any(token in text for token in ["ETF", "ISHARES", "VANGUARD", "MSCI", "SPDR"]):
        return "ETF"
    return "Aktie"


def normalize_uploaded_trades(raw_df: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    df = raw_df.copy()
    df.columns = [str(col).strip() for col in df.columns]

    # Already canonical format
    if set(CANONICAL_COLS).issubset(df.columns):
        normalized = df[CANONICAL_COLS].copy()
        normalized["side"] = normalized["side"].astype(str).str.upper()
        return normalized, "standard"

    # YUH export format
    yuh_cols = {"ACTIVITY TYPE", "ACTIVITY NAME", "DATE"}
    if yuh_cols.issubset(df.columns):
        parsed_rows: list[dict] = []
        for _, row in df.iterrows():
            activity_type = str(row.get("ACTIVITY TYPE", "")).upper()
            if "INVEST_ORDER_EXECUTED" not in activity_type:
                continue

            activity_name = str(row.get("ACTIVITY NAME", ""))
            qty_match = re.search(r"([\d'.,]+)x", activity_name)
            asset_match = re.search(r"x\s+(.+)", activity_name)
            quantity = float(str(qty_match.group(1)).replace("'", "").replace(",", "")) if qty_match else 0.0
            asset_name = asset_match.group(1).strip() if asset_match else str(row.get("ASSET", "Unbekannt"))
            symbol = str(row.get("ASSET", asset_name)).strip().upper()
            side = "BUY"
            if any(word in activity_name.upper() for word in ["SELL", "VERKAUF"]):
                side = "SELL"

            price = pd.to_numeric(row.get("PRICE PER UNIT", 0), errors="coerce")
            if pd.isna(price):
                price = pd.to_numeric(row.get("AMOUNT", 0), errors="coerce")

            currency = str(row.get("DEBIT CURRENCY") or row.get("CURRENCY") or "CHF")
            parsed_rows.append(
                {
                    "date": str(row.get("DATE", datetime.now().date().isoformat())),
                    "asset_name": asset_name,
                    "symbol": symbol,
                    "asset_type": infer_asset_type(asset_name, symbol),
                    "side": side,
                    "quantity": float(quantity),
                    "price": float(price) if not pd.isna(price) else 0.0,
                    "currency": currency,
                }
            )

        return pd.DataFrame(parsed_rows, columns=CANONICAL_COLS), "yuh"

    # Flexible mapping for generic broker exports
    alias_map = {
        "date": ["date", "datum", "executed at", "trade date"],
        "asset_name": ["asset_name", "name", "asset", "instrument", "security"],
        "symbol": ["symbol", "ticker", "isin", "asset symbol"],
        "asset_type": ["asset_type", "type", "category"],
        "side": ["side", "aktion", "action", "buy/sell", "transaction type"],
        "quantity": ["quantity", "menge", "qty", "units", "shares"],
        "price": ["price", "kaufpreis", "preis", "price per unit", "execution price"],
        "currency": ["currency", "währung", "ccy"],
    }

    lower_lookup = {str(c).strip().lower(): c for c in df.columns}
    mapped: dict[str, str] = {}
    for target, aliases in alias_map.items():
        for alias in aliases:
            if alias in lower_lookup:
                mapped[target] = lower_lookup[alias]
                break

    if not {"date", "asset_name", "symbol", "side", "quantity", "price"}.issubset(mapped):
        raise ValueError("Format nicht erkannt. Bitte CSV/Excel mit Handelsdaten hochladen (z.B. YUH Export).")

    normalized = pd.DataFrame()
    for col in CANONICAL_COLS:
        source_col = mapped.get(col)
        normalized[col] = df[source_col] if source_col else ""

    normalized["asset_type"] = normalized.apply(
        lambda r: str(r["asset_type"]).strip() if str(r["asset_type"]).strip() else infer_asset_type(str(r["asset_name"]), str(r["symbol"])),
        axis=1,
    )
    normalized["currency"] = normalized["currency"].replace("", "USD")
    normalized["side"] = normalized["side"].astype(str).str.upper().replace({"KAUF": "BUY", "VERKAUF": "SELL"})
    return normalized[CANONICAL_COLS], "mapped"


def clean_trades(df: pd.DataFrame) -> pd.DataFrame:
    cleaned = df.copy()
    cleaned["date"] = pd.to_datetime(cleaned["date"], errors="coerce")
    cleaned["quantity"] = pd.to_numeric(cleaned["quantity"], errors="coerce")
    cleaned["price"] = pd.to_numeric(cleaned["price"], errors="coerce")
    cleaned["side"] = cleaned["side"].astype(str).str.upper()
    cleaned["symbol"] = cleaned["symbol"].astype(str).str.upper().str.strip()
    cleaned["asset_name"] = cleaned["asset_name"].astype(str).str.strip()
    cleaned["currency"] = cleaned["currency"].astype(str).str.upper().str.strip().replace("", "USD")

    cleaned = cleaned.dropna(subset=["date", "quantity", "price"])
    cleaned = cleaned[cleaned["quantity"] > 0]
    cleaned = cleaned[cleaned["side"].isin(["BUY", "SELL"])]
    cleaned["date"] = cleaned["date"].dt.date.astype(str)
    return cleaned[CANONICAL_COLS].reset_index(drop=True)


def fetch_crypto_price(symbol: str) -> float | None:
    coin_id = CRYPTO_MAP.get(symbol.upper().replace("-USD", ""))
    if not coin_id:
        return None
    try:
        data = requests.get(
            f"https://api.coingecko.com/api/v3/simple/price?ids={coin_id}&vs_currencies=usd",
            timeout=8,
        ).json()
        return float(data[coin_id]["usd"])
    except Exception:
        return None


def fetch_yahoo_price(symbol: str) -> float | None:
    try:
        data = requests.get(f"https://query1.finance.yahoo.com/v7/finance/quote?symbols={symbol}", timeout=8).json()
        result = data.get("quoteResponse", {}).get("result", [])
        if not result:
            return None
        price = result[0].get("regularMarketPrice")
        return float(price) if price is not None else None
    except Exception:
        return None


def refresh_market_prices(tx: pd.DataFrame) -> tuple[int, list[str]]:
    updated = 0
    failed: list[str] = []
    for _, row in tx.sort_values("date").groupby("symbol").tail(1).iterrows():
        symbol = str(row["symbol"])
        price = fetch_crypto_price(symbol) if row["asset_type"] == "Krypto" else fetch_yahoo_price(symbol)
        if price is None:
            failed.append(symbol)
            continue
        st.session_state.market_prices[symbol] = price
        updated += 1
    st.session_state.last_price_update = datetime.now()
    return updated, failed


def calculate_fifo_portfolio(tx: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, float, list[str]]:
    if tx.empty:
        return pd.DataFrame(), pd.DataFrame(), 0.0, []

    tx = tx.copy()
    tx["date"] = pd.to_datetime(tx["date"])
    portfolio_rows: list[dict] = []
    lots_rows: list[dict] = []
    warnings: list[str] = []
    realized_total = 0.0

    for symbol, group in tx.sort_values("date").groupby("symbol"):
        lots: list[dict] = []
        realized_symbol = 0.0

        for _, row in group.iterrows():
            qty = float(row["quantity"])
            price = float(row["price"])
            if row["side"] == "BUY":
                lots.append({
                    "buy_date": row["date"],
                    "qty_remaining": qty,
                    "buy_price": price,
                    "asset_name": row["asset_name"],
                    "asset_type": row["asset_type"],
                    "currency": row["currency"],
                })
            else:
                qty_to_sell = qty
                for lot in lots:
                    if qty_to_sell <= 0:
                        break
                    if lot["qty_remaining"] <= 0:
                        continue
                    take = min(lot["qty_remaining"], qty_to_sell)
                    realized_symbol += take * (price - lot["buy_price"])
                    lot["qty_remaining"] -= take
                    qty_to_sell -= take
                if qty_to_sell > 0:
                    warnings.append(f"{symbol}: Verkauf größer als Bestand ({qty_to_sell:.4f} übrig)")

        open_lots = [lot for lot in lots if lot["qty_remaining"] > 0]
        if not open_lots:
            realized_total += realized_symbol
            continue

        latest = group.iloc[-1]
        market_price = float(st.session_state.market_prices.get(symbol, latest["price"]))
        qty_open = sum(lot["qty_remaining"] for lot in open_lots)
        cost_value = sum(lot["qty_remaining"] * lot["buy_price"] for lot in open_lots)
        market_value = qty_open * market_price
        unrealized = sum(lot["qty_remaining"] * (market_price - lot["buy_price"]) for lot in open_lots)

        portfolio_rows.append({
            "Asset": latest["asset_name"],
            "Symbol": symbol,
            "Typ": latest["asset_type"],
            "Währung": latest["currency"],
            "Stück": qty_open,
            "Aktueller Preis": market_price,
            "Einstandswert": cost_value,
            "Marktwert": market_value,
            "Unrealisiert": unrealized,
            "Realisiert": realized_symbol,
        })

        for lot in open_lots:
            lots_rows.append({
                "Symbol": symbol,
                "Asset": lot["asset_name"],
                "Kaufdatum": lot["buy_date"].date().isoformat(),
                "Menge offen": lot["qty_remaining"],
                "Kaufpreis": lot["buy_price"],
                "Aktueller Preis": market_price,
                "Lot PnL": lot["qty_remaining"] * (market_price - lot["buy_price"]),
                "Währung": lot["currency"],
            })

        realized_total += realized_symbol

    return pd.DataFrame(portfolio_rows), pd.DataFrame(lots_rows), realized_total, warnings


def add_transaction_form() -> None:
    st.subheader("➕ Transaktion hinzufügen")
    with st.form("add_transaction", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        tx_date = c1.date_input("Datum", value=date.today())
        asset_name = c2.text_input("Asset Name", placeholder="z.B. Vanguard FTSE All World")
        symbol = c3.text_input("Symbol", placeholder="z.B. AAPL oder BTC").upper().strip()

        c4, c5, c6 = st.columns(3)
        asset_type = c4.selectbox("Asset Typ", ASSET_TYPES)
        side = c5.selectbox("Aktion", ["BUY", "SELL"])
        currency = c6.selectbox("Währung", DEFAULT_CURRENCIES)

        c7, c8 = st.columns(2)
        quantity = c7.number_input("Menge", min_value=0.000001, value=1.0, step=0.1, format="%.6f")
        price = c8.number_input("Preis pro Stück", min_value=0.0, value=100.0, step=0.1)

        submitted = st.form_submit_button("Transaktion speichern", width="stretch")

    if submitted:
        if not asset_name or not symbol:
            st.error("Bitte Asset Name und Symbol angeben.")
            return
        row = pd.DataFrame([{
            "date": tx_date.isoformat(),
            "asset_name": asset_name,
            "symbol": symbol,
            "asset_type": asset_type,
            "side": side,
            "quantity": float(quantity),
            "price": float(price),
            "currency": currency,
        }])
        st.session_state.transactions = pd.concat([st.session_state.transactions, row], ignore_index=True)
        st.success("Transaktion gespeichert.")


def import_export_section() -> None:
    st.subheader("📥 / 📤 CSV & Excel Import/Export")
    tx = st.session_state.transactions

    st.download_button(
        "Transaktionen exportieren",
        tx.to_csv(index=False),
        file_name=f"transactions_{datetime.now().date().isoformat()}.csv",
        mime="text/csv",
        width="stretch",
    )

    uploaded = st.file_uploader("CSV oder Excel hochladen (z.B. YUH)", type=["csv", "xlsx", "xls"])
    if uploaded is None:
        return

    try:
        if uploaded.name.lower().endswith(".csv"):
            raw_df = pd.read_csv(StringIO(uploaded.getvalue().decode("utf-8-sig")), sep=None, engine="python")
        else:
            raw_df = pd.read_excel(uploaded)

        normalized, source_type = normalize_uploaded_trades(raw_df)
        cleaned = clean_trades(normalized)

        if cleaned.empty:
            st.warning("Keine verwertbaren Trades gefunden.")
            return

        st.info(f"{len(cleaned)} Trades erkannt (Format: {source_type}). Wähle aus, welche behalten werden sollen.")
        review_df = cleaned.copy()
        review_df.insert(0, "behalten", True)

        edited = st.data_editor(
            review_df,
            hide_index=True,
            width="stretch",
            num_rows="fixed",
            column_config={"behalten": st.column_config.CheckboxColumn("behalten", help="Trade importieren")},
            key="trade_review_editor",
        )

        keep_df = edited[edited["behalten"]].drop(columns=["behalten"])
        c1, c2 = st.columns(2)
        c1.caption(f"Ausgewählt: {len(keep_df)} / {len(edited)}")
        if c2.button("Ausgewählte Trades importieren", width="stretch"):
            st.session_state.transactions = pd.concat([st.session_state.transactions, keep_df], ignore_index=True)
            st.success(f"{len(keep_df)} Trades importiert, {len(edited) - len(keep_df)} verworfen.")

    except Exception as exc:
        st.error(f"Import fehlgeschlagen: {exc}")


ensure_state()
st.title("📈 Investment Portfolio Tracker")
st.caption("ETFs, Aktien und Kryptowährungen tracken inkl. Echtzeitpreise, FIFO-Lots und Gewinn/Verlust.")

transactions = st.session_state.transactions.copy()

with st.sidebar:
    st.header("⚙️ Portfolio Aktionen")
    if st.button("🔄 Portfolio mit Echtzeitpreisen aktualisieren", width="stretch"):
        with st.spinner("Lade aktuelle Preise..."):
            updated_count, failed_symbols = refresh_market_prices(transactions)
        if updated_count > 0:
            st.success(f"{updated_count} Preise aktualisiert.")
        if failed_symbols:
            st.warning("Keine Preise gefunden für: " + ", ".join(sorted(set(failed_symbols))))
    if st.session_state.last_price_update is not None:
        st.caption(f"Letztes Preisupdate: {st.session_state.last_price_update.strftime('%d.%m.%Y %H:%M:%S')}")

portfolio, lots, realized_total, warnings = calculate_fifo_portfolio(transactions)

if warnings:
    for warning in warnings:
        st.warning(warning)

invested_open = float(portfolio["Einstandswert"].sum()) if not portfolio.empty else 0.0
market_value = float(portfolio["Marktwert"].sum()) if not portfolio.empty else 0.0
unrealized_total = float(portfolio["Unrealisiert"].sum()) if not portfolio.empty else 0.0
total_pnl = realized_total + unrealized_total

m1, m2, m3, m4 = st.columns(4)
m1.metric("Einstand offene Positionen", f"{invested_open:,.2f}")
m2.metric("Aktueller Marktwert", f"{market_value:,.2f}")
m3.metric("Realisiert", f"{realized_total:,.2f}")
m4.metric("Gesamt Gewinn/Verlust", f"{total_pnl:,.2f}")

left, right = st.columns([2, 1])
with left:
    st.subheader("Portfolio Übersicht")
    if portfolio.empty:
        st.info("Noch keine offenen Positionen.")
    else:
        view = portfolio.copy()
        for col in ["Stück", "Aktueller Preis", "Einstandswert", "Marktwert", "Unrealisiert", "Realisiert"]:
            view[col] = view[col].round(2)
        st.dataframe(view, hide_index=True, width="stretch")

        c1, c2 = st.columns(2)
        with c1:
            fig_alloc = px.pie(portfolio, names="Asset", values="Marktwert", color="Typ", hole=0.45, title="Allokation")
            fig_alloc.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
            st.plotly_chart(fig_alloc, width="stretch")

        with c2:
            fig_lot_pnl = px.bar(
                lots.sort_values("Lot PnL", ascending=False),
                x="Symbol",
                y="Lot PnL",
                color="Asset",
                title="PnL je Kauf-Lot (separate Berechnung)",
                hover_data=["Kaufdatum", "Menge offen", "Kaufpreis", "Aktueller Preis"],
            )
            fig_lot_pnl.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
            st.plotly_chart(fig_lot_pnl, width="stretch")

    st.subheader("🧮 Offene Kauf-Lots (FIFO)")
    if lots.empty:
        st.info("Keine offenen Lots vorhanden.")
    else:
        lots_view = lots.copy()
        for col in ["Menge offen", "Kaufpreis", "Aktueller Preis", "Lot PnL"]:
            lots_view[col] = lots_view[col].round(4)
        st.dataframe(lots_view, hide_index=True, width="stretch")

with right:
    add_transaction_form()
    st.divider()
    import_export_section()

st.subheader("🧾 Transaktionshistorie")
st.dataframe(transactions.sort_values("date", ascending=False).reset_index(drop=True), hide_index=True, width="stretch")
