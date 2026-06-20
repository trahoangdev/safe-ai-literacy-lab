from __future__ import annotations

import sqlite3
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "safeai.db"
OUT_DIR = ROOT / "analysis"
FIG_DIR = OUT_DIR / "figures"

CATEGORY_ORDER = ["HALL", "OVER", "PRIV", "PINJ", "SYN", "HIGH"]
CATEGORY_LABELS = {
    "HALL": "Hallucination",
    "OVER": "Overreliance",
    "PRIV": "Privacy",
    "PINJ": "Prompt injection",
    "SYN": "Synthetic media",
    "HIGH": "High-stakes",
}


def ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def load_responses() -> pd.DataFrame:
    if not DB_PATH.exists():
        raise SystemExit(f"No database found at {DB_PATH}")
    with sqlite3.connect(DB_PATH) as conn:
        ensure_column(conn, "participants", "is_test", "INTEGER DEFAULT 0")
        return pd.read_sql_query(
            """
            SELECT
                r.participant_id,
                r.group_assignment,
                COALESCE(p.is_test, 0) AS is_test,
                p.role,
                p.ai_familiarity,
                p.main_use,
                r.phase,
                r.item_pair_id,
                r.item_id,
                r.category,
                r.category_label,
                r.selected_option_id,
                r.correct_option_id,
                r.is_correct,
                r.confidence,
                r.misconception_tags,
                r.timestamp
            FROM responses r
            LEFT JOIN participants p ON p.participant_id = r.participant_id
            ORDER BY r.timestamp
            """,
            conn,
        )


def complete_participants(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    df = df[df["is_test"].fillna(0).astype(int) == 0].copy()
    phase_counts = df.groupby("participant_id")["phase"].nunique()
    complete_ids = phase_counts[phase_counts == 2].index
    return df[df["participant_id"].isin(complete_ids)].copy()


def save_overall_plot(scores: pd.DataFrame) -> None:
    means = scores[["pre", "post"]].mean()
    ax = means.plot(kind="bar", color=["#184c45", "#d3542a"], width=0.55)
    ax.set_ylim(0, 1)
    ax.set_ylabel("Mean proportion correct")
    ax.set_title("Mean pre/post score")
    ax.bar_label(ax.containers[0], fmt="%.2f")
    plt.xticks(rotation=0)
    plt.tight_layout()
    plt.savefig(FIG_DIR / "overall_pre_post.png", dpi=220)
    plt.close()


def save_category_plot(df: pd.DataFrame) -> pd.DataFrame:
    category_scores = (
        df.groupby(["participant_id", "phase", "category"])["is_correct"]
        .mean()
        .reset_index()
        .groupby(["phase", "category"])["is_correct"]
        .mean()
        .unstack("phase")
        .reindex(CATEGORY_ORDER)
    )
    if {"pre", "post"}.issubset(category_scores.columns):
        category_scores["gain"] = category_scores["post"] - category_scores["pre"]
        plot_df = category_scores["gain"].rename(index=CATEGORY_LABELS)
        ax = plot_df.plot(kind="bar", color="#d3542a", width=0.65)
        ax.axhline(0, color="#1d2522", linewidth=0.8)
        ax.set_ylabel("Mean gain")
        ax.set_title("Mean score gain by risk category")
        plt.xticks(rotation=30, ha="right")
        plt.tight_layout()
        plt.savefig(FIG_DIR / "category_gain.png", dpi=220)
        plt.close()
    return category_scores


def save_overconfidence_plot(df: pd.DataFrame) -> pd.DataFrame:
    over = df.assign(overconfidence_error=(df["is_correct"].eq(0) & df["confidence"].eq("Cao")).astype(int))
    rates = over.groupby("phase")["overconfidence_error"].mean().reindex(["pre", "post"])
    ax = rates.plot(kind="bar", color=["#184c45", "#d3542a"], width=0.55)
    ax.set_ylim(0, max(0.25, float(rates.max() or 0) + 0.05))
    ax.set_ylabel("Wrong answers marked high confidence")
    ax.set_title("Overconfidence error rate")
    plt.xticks(rotation=0)
    plt.tight_layout()
    plt.savefig(FIG_DIR / "overconfidence_rate.png", dpi=220)
    plt.close()
    return rates.to_frame("overconfidence_error_rate")


def main() -> None:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    raw = load_responses()
    test_ids = raw.loc[raw["is_test"].fillna(0).astype(int) == 1, "participant_id"].nunique()
    df = complete_participants(raw)
    if df.empty:
        raise SystemExit("No complete pre/post responses found yet.")

    scores = df.groupby(["participant_id", "phase"])["is_correct"].mean().unstack()
    if not {"pre", "post"}.issubset(scores.columns):
        raise SystemExit("Need both pre and post phases for complete participants.")
    scores["gain"] = scores["post"] - scores["pre"]

    category_scores = save_category_plot(df)
    overconfidence = save_overconfidence_plot(df)
    save_overall_plot(scores)

    summary = pd.DataFrame(
        {
            "metric": [
                "n_complete",
                "n_test_excluded",
                "pre_mean",
                "post_mean",
                "gain_mean",
                "gain_median",
                "pre_overconfidence_error_rate",
                "post_overconfidence_error_rate",
            ],
            "value": [
                len(scores),
                test_ids,
                scores["pre"].mean(),
                scores["post"].mean(),
                scores["gain"].mean(),
                scores["gain"].median(),
                overconfidence.loc["pre", "overconfidence_error_rate"] if "pre" in overconfidence.index else None,
                overconfidence.loc["post", "overconfidence_error_rate"] if "post" in overconfidence.index else None,
            ],
        }
    )

    summary.to_csv(OUT_DIR / "summary_tables.csv", index=False)
    category_scores.to_csv(OUT_DIR / "category_scores.csv")
    scores.to_csv(OUT_DIR / "participant_scores.csv")

    print(summary.to_string(index=False))
    print(f"\nWrote figures to {FIG_DIR}")


if __name__ == "__main__":
    main()
