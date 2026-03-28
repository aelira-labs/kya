"""
KYA-gated DeFi Strategy Backtest
================================
Tests whether filtering DeFi token exposure by KYA Trust Score (PQS)
reduces drawdowns and improves risk-adjusted returns vs unfiltered basket.

Three noise scenarios simulate different KYA signal quality levels.
"""

import json
import urllib.request
import time
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pathlib import Path
from datetime import datetime, timedelta

OUT_DIR = Path(__file__).parent / "results"
OUT_DIR.mkdir(exist_ok=True)

# -- Token universe: Base DeFi tokens mapped to CoinGecko IDs --
TOKENS = {
    "AERO":   "aerodrome-finance",
    "MORPHO": "morpho",
    "BRETT":  "brett",
    "EXTRA":  "extra-finance",
    "cbETH":  "coinbase-wrapped-staked-eth",
    "wstETH": "wrapped-steth",
    "DAI":    "dai",
    "WELL":   "moonwell-artemis",
    "SEAM":   "seamless-protocol",
}

START_DATE = "2025-01-01"
END_DATE   = "2026-03-01"

# -- 1. Fetch price data (DeFiLlama) --

def fetch_defillama_prices(coin_id: str) -> pd.DataFrame | None:
    """Fetch daily prices from DeFiLlama (free, no auth)."""
    t_start = int(datetime.strptime(START_DATE, "%Y-%m-%d").timestamp())

    url = (
        f"https://coins.llama.fi/chart/coingecko:{coin_id}"
        f"?start={t_start}&span=450&period=1d"
    )
    headers = {"User-Agent": "AsterPay-Backtest/1.0"}

    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
    except Exception as e:
        print(f"  [SKIP] {coin_id}: {e}")
        return None

    coins_key = f"coingecko:{coin_id}"
    if "coins" not in data or coins_key not in data["coins"]:
        print(f"  [SKIP] {coin_id}: not found in DeFiLlama")
        return None

    prices_raw = data["coins"][coins_key].get("prices", [])
    if len(prices_raw) < 30:
        print(f"  [SKIP] {coin_id}: insufficient data ({len(prices_raw)} points)")
        return None

    df = pd.DataFrame(prices_raw, columns=["timestamp", "price"])
    df["date"] = pd.to_datetime(df["timestamp"], unit="s").dt.normalize()
    df = df.drop_duplicates(subset="date", keep="first")
    df = df.set_index("date").sort_index()

    start_dt = pd.Timestamp(START_DATE)
    end_dt = pd.Timestamp(END_DATE)
    df = df[(df.index >= start_dt) & (df.index <= end_dt)]

    if len(df) < 30:
        print(f"  [SKIP] {coin_id}: only {len(df)} days in range")
        return None

    result = pd.DataFrame({
        "open": df["price"].shift(1),
        "close": df["price"],
    })
    result["open"] = result["open"].fillna(result["close"])
    print(f"  [OK] {coin_id}: {len(result)} days")
    return result


def fetch_all_prices() -> tuple[pd.DataFrame, list[str]]:
    """Fetch prices for all tokens, return MultiIndex DataFrame + kept token list."""
    cache_file = OUT_DIR / "price_cache.json"

    all_frames = {}
    kept = []

    print("\nFetching price data from DeFiLlama (free, no auth)...")
    for symbol, cg_id in TOKENS.items():
        df = fetch_defillama_prices(cg_id)
        if df is not None and len(df) >= 60:
            all_frames[symbol] = df
            kept.append(symbol)
        time.sleep(1.5)  # DeFiLlama is generous but be polite

    if not kept:
        raise RuntimeError("No tokens with sufficient price data!")

    date_range = pd.date_range(START_DATE, END_DATE, freq="D")

    arrays = {}
    for symbol in kept:
        df = all_frames[symbol].reindex(date_range)
        df = df.ffill().bfill()
        arrays[(symbol, "open")]  = df["open"]
        arrays[(symbol, "close")] = df["close"]

    arrays[("USDC", "open")]  = pd.Series(1.0, index=date_range)
    arrays[("USDC", "close")] = pd.Series(1.0, index=date_range)

    prices = pd.DataFrame(arrays)
    prices.columns = pd.MultiIndex.from_tuples(prices.columns)
    prices.index.name = "date"

    print(f"\nKept {len(kept)} tokens: {', '.join(kept)}")
    print(f"Date range: {prices.index[0].date()} to {prices.index[-1].date()} ({len(prices)} days)")

    return prices, kept


# -- 2. Synthetic PQS generation --

def generate_pqs(prices: pd.DataFrame, tokens: list[str],
                 sigma_scenarios: dict[str, float], seed: int = 42) -> dict[str, pd.DataFrame]:
    """Generate informed PQS: partially predictive of 5-day forward returns."""
    close_df = prices.xs("close", axis=1, level=1)[tokens]
    fwd5 = (close_df.shift(-5) / close_df - 1.0).fillna(0.0)

    rng = np.random.default_rng(seed)
    z = rng.normal(0, 1, size=fwd5.shape)

    results = {}
    for label, sigma in sigma_scenarios.items():
        eps = sigma * z
        pqs = 55.0 + 40.0 * fwd5.values + eps
        pqs = np.clip(pqs, 0.0, 100.0)
        results[label] = pd.DataFrame(pqs, index=fwd5.index, columns=tokens)

    return results


# -- 3. Strategy engine --

def run_kya_strategy(prices: pd.DataFrame, pqs: pd.DataFrame,
                     tokens: list[str]) -> dict:
    """Run KYA-gated weekly rebalance strategy with PQS filter + stop-loss."""
    dates = prices.index
    assets = tokens + ["USDC"]

    V_list, V_dates = [], []
    w_prev = {a: (1.0 if a == "USDC" else 0.0) for a in assets}
    entry_price = {t: None for t in tokens}
    scheduled_sell: set[str] = set()
    rebalance_target: dict | None = None
    V_prev = 1.0

    pqs_exits = 0
    stop_exits = 0
    daily_usdc = []

    for t in dates:
        w_current = w_prev.copy()

        if rebalance_target is not None:
            w_current = rebalance_target.copy()
            rebalance_target = None
            for token in tokens:
                if w_current.get(token, 0) > 0:
                    entry_price[token] = prices.loc[t, (token, "open")]
                else:
                    entry_price[token] = None

        for token in list(scheduled_sell):
            if w_current.get(token, 0) > 0:
                w_current["USDC"] = w_current.get("USDC", 0) + w_current[token]
                w_current[token] = 0.0
                entry_price[token] = None
        scheduled_sell.clear()

        total_w = sum(w_current.values())
        if total_w <= 0:
            w_current = {a: 0.0 for a in assets}
            w_current["USDC"] = 1.0
            total_w = 1.0
        for a in assets:
            w_current[a] /= total_w

        daily_usdc.append(w_current.get("USDC", 0))

        R_t = 0.0
        for a in assets:
            op = prices.loc[t, (a, "open")]
            cl = prices.loc[t, (a, "close")]
            if op > 0:
                R_t += w_current.get(a, 0) * (cl / op - 1.0)

        V_t = V_prev * (1.0 + R_t)
        V_list.append(V_t)
        V_dates.append(t)

        if t.weekday() == 0:
            eligible = []
            for token in tokens:
                op = prices.loc[t, (token, "open")]
                cl = prices.loc[t, (token, "close")]
                if pd.isna(op) or pd.isna(cl) or op <= 0:
                    continue
                pqs_val = pqs.loc[t, token] if t in pqs.index else np.nan
                if not np.isnan(pqs_val) and pqs_val >= 40.0:
                    eligible.append(token)

            if len(eligible) == 0:
                rebalance_target = {a: 0.0 for a in assets}
                rebalance_target["USDC"] = 1.0
            else:
                w_eq = 1.0 / len(eligible)
                w_cap = {a: 0.0 for a in assets}
                for token in eligible:
                    w_cap[token] = min(w_eq, 0.20)
                w_tokens = sum(w_cap[token] for token in eligible)
                w_cap["USDC"] = 1.0 - w_tokens
                rebalance_target = w_cap

        for token in tokens:
            if w_current.get(token, 0) > 0:
                pqs_val = pqs.loc[t, token] if t in pqs.index else np.nan
                if not np.isnan(pqs_val) and pqs_val < 30.0:
                    scheduled_sell.add(token)
                    pqs_exits += 1
                    continue
                if entry_price[token] is not None and entry_price[token] > 0:
                    cl = prices.loc[t, (token, "close")]
                    dd = cl / entry_price[token] - 1.0
                    if dd <= -0.15:
                        scheduled_sell.add(token)
                        stop_exits += 1

        V_prev = V_t
        w_prev = w_current.copy()

    equity = pd.Series(V_list, index=V_dates, name="equity")
    returns = equity.pct_change().fillna(0.0)

    return {
        "equity": equity,
        "returns": returns,
        "avg_usdc": float(np.mean(daily_usdc)),
        "pqs_exits": pqs_exits,
        "stop_exits": stop_exits,
    }


def run_benchmark(prices: pd.DataFrame, tokens: list[str]) -> dict:
    """Equal-weight buy-and-hold benchmark (no KYA filter, no rebalancing)."""
    dates = prices.index
    n = len(tokens)
    w0 = np.ones(n) / n
    V0 = 1.0

    open0 = np.array([prices.loc[dates[0], (t, "open")] for t in tokens])
    q = w0 * V0 / open0

    V_list = []
    for t in dates:
        closes = np.array([prices.loc[t, (tok, "close")] for tok in tokens])
        V_list.append(float((q * closes).sum()))

    equity = pd.Series(V_list, index=dates, name="equity")
    returns = equity.pct_change().fillna(0.0)

    return {"equity": equity, "returns": returns}


# -- 4. Metrics --

def compute_metrics(ret: pd.Series, equity: pd.Series,
                    avg_usdc: float | None = None,
                    pqs_exits: int = 0, stop_exits: int = 0) -> dict:
    N = len(ret)
    cum_ret = float((1.0 + ret).prod() - 1.0)
    ann_ret = float((1.0 + cum_ret) ** (365.0 / N) - 1.0)
    vol = float(ret.std() * np.sqrt(365.0))
    sharpe = ann_ret / vol if vol > 0 else 0.0

    neg = ret[ret < 0]
    down_vol = float(neg.std() * np.sqrt(365.0)) if len(neg) > 0 else 0.0
    sortino = ann_ret / down_vol if down_vol > 0 else 0.0

    running_max = equity.cummax()
    dd = equity / running_max - 1.0
    max_dd = float(dd.min())

    return {
        "CumReturn": f"{cum_ret*100:.1f}%",
        "AnnReturn": f"{ann_ret*100:.1f}%",
        "Volatility": f"{vol*100:.1f}%",
        "Sharpe": f"{sharpe:.2f}",
        "Sortino": f"{sortino:.2f}",
        "MaxDD": f"{max_dd*100:.1f}%",
        "AvgUSDC": f"{avg_usdc*100:.1f}%" if avg_usdc is not None else "-",
        "PQS_Exits": str(pqs_exits),
        "StopLoss_Exits": str(stop_exits),
    }


# -- 5. Charts --

def plot_equity_curves(bench_eq: pd.Series,
                       scenario_eqs: dict[str, pd.Series],
                       filename: str = "equity_curves.png"):
    fig, ax = plt.subplots(figsize=(14, 7))

    colors = {"Benchmark": "#6366f1", "A (s=25, noisy)": "#ef4444",
              "B (s=12, moderate)": "#f59e0b", "C (s=5, strong)": "#10b981"}

    ax.plot(bench_eq.index, bench_eq.values, label="Benchmark (EW buy-hold)",
            color=colors["Benchmark"], linewidth=2)

    labels = {"A": "A (s=25, noisy)", "B": "B (s=12, moderate)", "C": "C (s=5, strong)"}
    for label, eq in scenario_eqs.items():
        display = labels.get(label, label)
        ax.plot(eq.index, eq.values, label=f"KYA-gated {display}",
                color=colors.get(display, "#888"), linewidth=1.5, alpha=0.85)

    ax.axhline(y=1.0, color="#999", linestyle="--", alpha=0.4)
    ax.set_title("KYA-Gated Strategy vs Equal-Weight Benchmark", fontsize=16, fontweight="bold")
    ax.set_ylabel("Portfolio Value (starting $1.00)")
    ax.set_xlabel("Date")
    ax.legend(loc="best", fontsize=10)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    path = OUT_DIR / filename
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"  -> Saved: {path}")


def plot_drawdowns(bench_eq: pd.Series,
                   scenario_eqs: dict[str, pd.Series],
                   filename: str = "drawdown_curves.png"):
    fig, ax = plt.subplots(figsize=(14, 7))

    def dd_series(eq):
        return eq / eq.cummax() - 1.0

    colors = {"Benchmark": "#6366f1", "A": "#ef4444", "B": "#f59e0b", "C": "#10b981"}

    bench_dd = dd_series(bench_eq)
    ax.fill_between(bench_dd.index, bench_dd.values, 0, alpha=0.15, color=colors["Benchmark"])
    ax.plot(bench_dd.index, bench_dd.values, label="Benchmark",
            color=colors["Benchmark"], linewidth=1.5)

    for label, eq in scenario_eqs.items():
        dd = dd_series(eq)
        ax.plot(dd.index, dd.values, label=f"Scenario {label}",
                color=colors.get(label, "#888"), linewidth=1.2, alpha=0.85)

    ax.set_title("Drawdown: KYA-Gated vs Benchmark", fontsize=16, fontweight="bold")
    ax.set_ylabel("Drawdown from Peak")
    ax.set_xlabel("Date")
    ax.legend(loc="best", fontsize=10)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    path = OUT_DIR / filename
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"  -> Saved: {path}")


# -- 6. Main --

def main():
    print("=" * 60)
    print("  AsterPay KYA Backtest - Informed PQS (3 scenarios)")
    print("=" * 60)

    prices, kept_tokens = fetch_all_prices()

    scenarios = {"A": 25.0, "B": 12.0, "C": 5.0}
    pqs_data = generate_pqs(prices, kept_tokens, scenarios)

    print("\n-- Running Benchmark (EW Buy-and-Hold) --")
    bench = run_benchmark(prices, kept_tokens)
    bench_metrics = compute_metrics(bench["returns"], bench["equity"])
    print(f"  Benchmark CumReturn: {bench_metrics['CumReturn']}")

    strategy_results = {}
    all_metrics = {"Benchmark": bench_metrics}

    for label in ["A", "B", "C"]:
        sigma = scenarios[label]
        print(f"\n-- Running Scenario {label} (noise = {sigma}) --")
        res = run_kya_strategy(prices, pqs_data[label], kept_tokens)
        strategy_results[label] = res
        m = compute_metrics(res["returns"], res["equity"],
                            res["avg_usdc"], res["pqs_exits"], res["stop_exits"])
        all_metrics[label] = m
        print(f"  CumReturn: {m['CumReturn']} | Sharpe: {m['Sharpe']} | MaxDD: {m['MaxDD']}")
        print(f"  PQS exits: {m['PQS_Exits']} | Stop-loss exits: {m['StopLoss_Exits']} | Avg USDC: {m['AvgUSDC']}")

    print("\n-- Summary Table --")
    header = f"{'Metric':<18} {'Benchmark':>12} {'Sc.A (s=25)':>12} {'Sc.B (s=12)':>12} {'Sc.C (s=5)':>12}"
    print(header)
    print("-" * len(header))
    for key in ["CumReturn", "AnnReturn", "Volatility", "Sharpe", "Sortino",
                "MaxDD", "AvgUSDC", "PQS_Exits", "StopLoss_Exits"]:
        row = f"{key:<18}"
        for col in ["Benchmark", "A", "B", "C"]:
            row += f" {all_metrics[col].get(key, '-'):>12}"
        print(row)

    print("\n-- Generating Charts --")
    scenario_eqs = {label: res["equity"] for label, res in strategy_results.items()}
    plot_equity_curves(bench["equity"], scenario_eqs)
    plot_drawdowns(bench["equity"], scenario_eqs)

    results_json = OUT_DIR / "backtest_results.json"
    with open(results_json, "w") as f:
        json.dump(all_metrics, f, indent=2)
    print(f"  -> Saved: {results_json}")

    print("\n" + "=" * 60)
    print("  Backtest complete!")
    print("=" * 60)


if __name__ == "__main__":
    main()
