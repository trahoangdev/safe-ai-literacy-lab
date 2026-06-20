from __future__ import annotations

import csv
import hashlib
import json
import os
import random
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st


ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "safeai.db"
BACKUP_CSV = DATA_DIR / "responses_backup.csv"
QUIZ_PATH = DATA_DIR / "quiz_items.json"
MODULE_PATH = ROOT / "docs" / "module_content.md"

CATEGORY_ORDER = ["HALL", "OVER", "PRIV", "PINJ", "SYN", "HIGH"]
CATEGORY_SHORT = {
    "HALL": "Ảo giác mô hình",
    "OVER": "Quá phụ thuộc",
    "PRIV": "Quyền riêng tư",
    "PINJ": "Tiêm lệnh",
    "SYN": "Nội dung tổng hợp",
    "HIGH": "Tình huống hệ trọng",
}
CATEGORY_TAGS = {
    "HALL": "ẢO GIÁC",
    "OVER": "PHỤ THUỘC",
    "PRIV": "RIÊNG TƯ",
    "PINJ": "TIÊM LỆNH",
    "SYN": "TIN GIẢ",
    "HIGH": "HỆ TRỌNG",
}
CONFIDENCE_LABELS = ["Thấp", "Trung bình", "Cao"]
ADMIN_PASSCODE_NAME = "ADMIN_PASSCODE"


st.set_page_config(
    page_title="SafeAI Literacy Lab",
    page_icon="",
    layout="wide",
    initial_sidebar_state="collapsed",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@st.cache_data(show_spinner=False)
def load_items() -> list[dict]:
    with QUIZ_PATH.open("r", encoding="utf-8") as f:
        items = json.load(f)
    return sorted(items, key=lambda x: (CATEGORY_ORDER.index(x["category"]), x["item_pair_id"], x["split"]))


@st.cache_data(show_spinner=False)
def load_module() -> str:
    return MODULE_PATH.read_text(encoding="utf-8")


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS participants (
                participant_id TEXT PRIMARY KEY,
                created_at TEXT,
                completed_at TEXT,
                group_assignment TEXT,
                ai_familiarity TEXT,
                main_use TEXT,
                role TEXT,
                age_confirmed INTEGER,
                consented INTEGER,
                is_test INTEGER DEFAULT 0
            )
            """
        )
        ensure_column(conn, "participants", "is_test", "INTEGER DEFAULT 0")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS responses (
                response_id INTEGER PRIMARY KEY AUTOINCREMENT,
                participant_id TEXT,
                group_assignment TEXT,
                phase TEXT,
                item_pair_id TEXT,
                item_id TEXT,
                category TEXT,
                category_label TEXT,
                selected_option_id TEXT,
                selected_option_text TEXT,
                correct_option_id TEXT,
                is_correct INTEGER,
                confidence TEXT,
                display_order_json TEXT,
                misconception_tags TEXT,
                timestamp TEXT,
                UNIQUE(participant_id, phase, item_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                participant_id TEXT,
                event_type TEXT,
                timestamp TEXT
            )
            """
        )


def log_event(event_type: str) -> None:
    pid = st.session_state.get("participant_id")
    if not pid:
        return
    with connect() as conn:
        conn.execute(
            "INSERT INTO events (participant_id, event_type, timestamp) VALUES (?, ?, ?)",
            (pid, event_type, now_iso()),
        )


def save_participant(profile: dict) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO participants (
                participant_id, created_at, completed_at, group_assignment,
                ai_familiarity, main_use, role, age_confirmed, consented, is_test
            )
            VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(participant_id) DO UPDATE SET
                group_assignment = excluded.group_assignment,
                ai_familiarity = excluded.ai_familiarity,
                main_use = excluded.main_use,
                role = excluded.role,
                age_confirmed = excluded.age_confirmed,
                consented = excluded.consented,
                is_test = excluded.is_test
            """,
            (
                st.session_state.participant_id,
                st.session_state.created_at,
                profile["group_assignment"],
                profile["ai_familiarity"],
                profile["main_use"],
                profile["role"],
                int(profile["age_confirmed"]),
                int(profile["consented"]),
                int(profile["is_test"]),
            ),
        )


def mark_completed() -> bool:
    with connect() as conn:
        result = conn.execute(
            "UPDATE participants SET completed_at = ? WHERE participant_id = ? AND completed_at IS NULL",
            (now_iso(), st.session_state.participant_id),
        )
        row = conn.execute(
            "SELECT completed_at FROM participants WHERE participant_id = ?",
            (st.session_state.participant_id,),
        ).fetchone()
    is_completed = bool(row and row[0])
    if result.rowcount:
        log_event("completed")
        st.session_state.completion_logged = True
    return is_completed


def stable_shuffle(options: list[dict], participant_id: str, phase: str, item_id: str) -> list[dict]:
    seed_text = f"{participant_id}:{phase}:{item_id}"
    seed = int(hashlib.sha256(seed_text.encode("utf-8")).hexdigest(), 16) % (2**32)
    rng = random.Random(seed)
    shuffled = list(options)
    rng.shuffle(shuffled)
    return shuffled


def items_for_phase(phase: str) -> list[dict]:
    return [item for item in load_items() if item["split"] == phase]


def save_phase_responses(phase: str, answers: list[dict]) -> None:
    with connect() as conn:
        for row in answers:
            conn.execute(
                """
                INSERT INTO responses (
                    participant_id, group_assignment, phase, item_pair_id, item_id,
                    category, category_label, selected_option_id, selected_option_text,
                    correct_option_id, is_correct, confidence, display_order_json,
                    misconception_tags, timestamp
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(participant_id, phase, item_id) DO UPDATE SET
                    selected_option_id = excluded.selected_option_id,
                    selected_option_text = excluded.selected_option_text,
                    is_correct = excluded.is_correct,
                    confidence = excluded.confidence,
                    display_order_json = excluded.display_order_json,
                    timestamp = excluded.timestamp
                """,
                (
                    st.session_state.participant_id,
                    st.session_state.group_assignment,
                    phase,
                    row["item_pair_id"],
                    row["item_id"],
                    row["category"],
                    row["category_label"],
                    row["selected_option_id"],
                    row["selected_option_text"],
                    row["correct_option_id"],
                    int(row["is_correct"]),
                    row["confidence"],
                    json.dumps(row["display_order"], ensure_ascii=False),
                    ",".join(row["misconception_tags"]),
                    now_iso(),
                ),
            )
    export_backup_csv()
    log_event(f"{phase}_done")


def export_backup_csv() -> pd.DataFrame:
    df = responses_dataframe()
    if not df.empty:
        df.to_csv(BACKUP_CSV, index=False, encoding="utf-8-sig", quoting=csv.QUOTE_MINIMAL)
    return df


def responses_dataframe() -> pd.DataFrame:
    with connect() as conn:
        return pd.read_sql_query(
            """
            SELECT
                r.participant_id,
                r.group_assignment,
                p.is_test,
                p.role,
                p.ai_familiarity,
                p.main_use,
                r.phase,
                r.item_pair_id,
                r.item_id,
                r.category,
                r.category_label,
                r.selected_option_id,
                r.selected_option_text,
                r.correct_option_id,
                r.is_correct,
                r.confidence,
                r.display_order_json,
                r.misconception_tags,
                r.timestamp
            FROM responses r
            LEFT JOIN participants p ON p.participant_id = r.participant_id
            ORDER BY r.timestamp
            """,
            conn,
        )


def participants_dataframe() -> pd.DataFrame:
    with connect() as conn:
        return pd.read_sql_query("SELECT * FROM participants ORDER BY created_at", conn)


def events_dataframe() -> pd.DataFrame:
    with connect() as conn:
        return pd.read_sql_query(
            """
            SELECT
                e.event_id,
                e.participant_id,
                p.is_test,
                e.event_type,
                e.timestamp
            FROM events e
            LEFT JOIN participants p ON p.participant_id = e.participant_id
            ORDER BY e.timestamp
            """,
            conn,
        )


def participant_scores(participant_id: str) -> pd.DataFrame:
    df = responses_dataframe()
    return df[df["participant_id"] == participant_id].copy()


def phase_score(df: pd.DataFrame, phase: str) -> tuple[int, int]:
    phase_df = df[df["phase"] == phase]
    total = len(phase_df)
    correct = int(phase_df["is_correct"].sum()) if total else 0
    return correct, total


def completion_counts() -> tuple[int, int]:
    participants = participants_dataframe()
    if participants.empty:
        return 0, 0
    return len(participants), int(participants["completed_at"].notna().sum())


def configured_admin_passcode() -> str | None:
    expected = os.environ.get(ADMIN_PASSCODE_NAME)
    try:
        expected = st.secrets.get(ADMIN_PASSCODE_NAME, expected)
    except Exception:
        pass
    return expected


def inject_css() -> None:
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Be+Vietnam+Pro:wght@350;400;500;600;700&family=IBM+Plex+Mono:wght@500;600&family=Playfair+Display:wght@500;600&display=swap');

        :root {
            --color-linen: #fafffa;
            --color-obsidian-ink: #121613;
            --color-pure-black: #000000;
            --color-bark: #232924;
            --color-sage: #516254;
            --color-mist: #c8d2c8;
            --color-voltage: #2bee4b;
            --color-moss-glow: #93b799;
            --color-pollen: #c4e4c9;
            --font-display: 'Playfair Display', Georgia, serif;
            --font-body: 'Be Vietnam Pro', sans-serif;
            --font-mono: 'IBM Plex Mono', monospace;
            --radius-small: 5px;
            --radius-button: 10px;
            --radius-panel: 14px;
            --shadow-voltage: rgba(16, 94, 29, 0.45) 1px 8px 20px 0px, rgba(18, 146, 39, 0.25) 1px 8px 20px 0px;
        }

        html {
            scroll-behavior: smooth;
        }

        html, body, [class*="css"], .stMarkdown, .stText, .stRadio, .stSelectbox, .stCheckbox {
            font-family: var(--font-body);
            letter-spacing: 0;
        }

        .stApp {
            background:
              linear-gradient(90deg, rgba(18,22,19,0.035) 1px, transparent 1px),
              linear-gradient(rgba(18,22,19,0.035) 1px, transparent 1px),
              var(--color-linen);
            background-size: 52px 52px;
            color: var(--color-obsidian-ink);
        }

        [data-testid="stToolbar"], [data-testid="stDecoration"], #MainMenu, footer {
            visibility: hidden;
        }

        .block-container {
            max-width: 1180px;
            padding-top: 56px;
            padding-bottom: 80px;
            overflow: visible;
        }

        h1, h2, h3, h4 {
            letter-spacing: 0;
            color: var(--color-obsidian-ink);
        }

        h1 {
            font-family: var(--font-display);
            font-weight: 500;
            font-size: clamp(3.2rem, 9vw, 8.8rem);
            line-height: 1.02;
            margin: 0 0 0.7rem;
            overflow: visible;
            padding: 0.08em 0 0.1em;
        }

        h2 {
            font-family: var(--font-display);
            font-size: clamp(2rem, 4.5vw, 4.6rem);
            font-weight: 500;
            line-height: 1;
        }

        h4 {
            font-size: clamp(1.05rem, 1.5vw, 1.35rem);
            line-height: 1.25;
            margin-bottom: 0.8rem;
        }

        ::selection {
            background: var(--color-voltage);
            color: var(--color-pure-black);
        }

        .lab-kicker {
            color: var(--color-sage);
            font-family: var(--font-mono);
            font-size: 0.75rem;
            font-weight: 600;
            text-transform: uppercase;
            margin-bottom: 22px;
        }

        .lab-nav {
            align-items: center;
            border-bottom: 1px solid var(--color-obsidian-ink);
            display: flex;
            justify-content: space-between;
            margin-bottom: 52px;
            min-height: 54px;
            overflow: visible;
            padding: 4px 0 18px;
        }

        .lab-wordmark {
            font-weight: 700;
            font-size: 0.95rem;
            line-height: 1.4;
            padding-top: 2px;
        }

        .lab-wordmark span {
            color: var(--color-voltage);
        }

        .lab-mark {
            align-items: center;
            display: flex;
            gap: 14px;
            color: var(--color-sage);
            font-size: 0.9rem;
            line-height: 1.4;
        }

        .lab-mark strong {
            color: var(--color-voltage);
            font-family: var(--font-mono);
            font-size: 1.2rem;
        }

        .lab-hero {
            display: grid;
            gap: 28px;
            grid-template-columns: minmax(0, 1.45fr) minmax(260px, 0.55fr);
            margin-bottom: 40px;
            overflow: visible;
        }

        .lab-compact {
            align-items: end;
            display: grid;
            gap: 24px;
            grid-template-columns: minmax(0, 1fr) minmax(220px, 0.45fr);
            margin-bottom: 28px;
            overflow: visible;
        }

        .lab-compact h1 {
            font-size: clamp(2.2rem, 6vw, 5.4rem);
            margin-bottom: 0;
        }

        .lab-hero h1,
        .lab-compact h1 {
            font-family: var(--font-display) !important;
            font-weight: 500 !important;
            line-height: 1.04 !important;
            overflow: visible !important;
        }

        .lab-hero-copy {
            align-self: end;
            border-left: 2px solid var(--color-voltage);
            color: var(--color-bark);
            font-size: 1rem;
            line-height: 1.55;
            padding-left: 22px;
        }

        .voltage-tick {
            background: var(--color-voltage);
            height: 3px;
            margin: 18px 0 0;
            width: 58px;
        }

        .step-rail {
            border-bottom: 1px solid var(--color-mist);
            border-top: 1px solid var(--color-mist);
            display: grid;
            gap: 0;
            grid-template-columns: repeat(6, minmax(0, 1fr));
            margin: 34px 0 40px;
        }

        .step-node {
            min-height: 76px;
            padding: 14px 12px;
            position: relative;
        }

        .step-node + .step-node {
            border-left: 1px solid var(--color-mist);
        }

        .step-node span {
            color: var(--color-sage);
            display: block;
            font-family: var(--font-mono);
            font-size: 0.7rem;
            margin-bottom: 7px;
        }

        .step-node strong {
            color: var(--color-obsidian-ink);
            display: block;
            font-size: 0.82rem;
            font-weight: 500;
            line-height: 1.2;
        }

        .step-node.active {
            background: var(--color-obsidian-ink);
        }

        .step-node.active span,
        .step-node.active strong {
            color: var(--color-linen);
        }

        .step-node.active::after {
            background: var(--color-voltage);
            bottom: -1px;
            content: "";
            height: 4px;
            left: 0;
            position: absolute;
            width: 100%;
        }

        .lab-panel {
            background: transparent;
            border-left: 3px solid var(--color-voltage);
            color: var(--color-bark);
            font-size: 1.02rem;
            line-height: 1.55;
            margin: 28px 0 32px;
            max-width: 760px;
            padding: 8px 0 8px 24px;
        }

        .metric-strip {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 0;
            margin: 16px 0 34px;
            border-bottom: 1px solid var(--color-mist);
            border-top: 1px solid var(--color-mist);
        }

        .metric {
            background: transparent;
            padding: 18px 18px 20px 0;
        }

        .metric + .metric {
            border-left: 1px solid var(--color-mist);
            padding-left: 18px;
        }

        .metric span {
            color: var(--color-sage);
            display: block;
            font-family: var(--font-mono);
            font-size: 0.72rem;
            margin-bottom: 10px;
            text-transform: uppercase;
        }

        .metric strong {
            display: block;
            font-family: var(--font-display);
            font-size: clamp(1.8rem, 4vw, 3.7rem);
            font-weight: 500;
            line-height: 0.95;
            color: var(--color-obsidian-ink);
        }

        .question-box {
            background: rgba(250, 255, 250, 0.72);
            border-top: 1px solid var(--color-obsidian-ink);
            margin: 34px 0 18px;
            padding: 22px 0 10px;
        }

        .category-tag {
            display: inline-block;
            font-family: var(--font-mono);
            color: var(--color-pure-black);
            background: var(--color-voltage);
            border-radius: var(--radius-small);
            padding: 0.18rem 0.5rem;
            font-size: 0.68rem;
            margin-bottom: 0.7rem;
        }

        .question-meta {
            color: var(--color-sage);
            font-family: var(--font-mono);
            font-size: 0.76rem;
            margin-left: 8px;
        }

        .question-box p {
            color: var(--color-bark);
            font-size: 1rem;
            line-height: 1.55;
            max-width: 920px;
        }

        div[role="radiogroup"] {
            display: grid;
            gap: 8px;
        }

        div[role="radiogroup"] label {
            background: rgba(255,255,255,0.22);
            border: 1px solid var(--color-mist);
            border-radius: var(--radius-button);
            min-height: 48px;
            padding: 9px 12px;
            transition: border-color 160ms ease, background 160ms ease, transform 160ms ease;
        }

        div[role="radiogroup"] label:hover {
            background: rgba(43,238,75,0.09);
            border-color: var(--color-obsidian-ink);
            transform: translateY(-1px);
        }

        div[role="radiogroup"] label:has(input:checked) {
            background: rgba(43,238,75,0.18);
            border-color: var(--color-obsidian-ink);
        }

        .stAlert {
            background: transparent;
            border: 1px solid var(--color-mist);
            border-radius: var(--radius-panel);
        }

        [data-testid="stForm"] {
            background: transparent;
            border: 0;
            padding: 0;
        }

        .lab-notice {
            border: 1px solid var(--color-mist);
            border-left: 3px solid var(--color-voltage);
            color: var(--color-bark);
            font-size: 0.98rem;
            line-height: 1.45;
            margin: 22px 0 12px;
            padding: 18px 20px;
        }

        .stSelectbox div[data-baseweb="select"] > div,
        .stTextInput input {
            background: var(--color-linen);
            border-color: var(--color-mist);
        }

        .stButton > button, .stDownloadButton > button {
            background: var(--color-voltage);
            border: 1px solid var(--color-voltage);
            border-radius: var(--radius-button);
            box-shadow: var(--shadow-voltage);
            color: var(--color-pure-black);
            font-size: 0.88rem;
            font-weight: 700;
            min-height: 48px;
            padding: 0.65rem 1.4rem;
            text-transform: uppercase;
            transition: transform 180ms ease, box-shadow 180ms ease, background 180ms ease;
        }

        .stButton > button:hover, .stDownloadButton > button:hover {
            background: var(--color-voltage);
            border-color: var(--color-voltage);
            color: var(--color-pure-black);
            transform: translateY(-2px);
            box-shadow: rgba(16, 94, 29, 0.35) 1px 12px 28px 0px, rgba(18, 146, 39, 0.22) 1px 10px 22px 0px;
        }

        .stButton > button:focus, .stDownloadButton > button:focus {
            border-color: var(--color-pure-black);
            box-shadow: 0 0 0 3px rgba(43,238,75,0.35);
        }

        .stProgress > div > div > div > div {
            background-color: var(--color-voltage);
        }

        .stProgress > div > div {
            background-color: var(--color-mist);
        }

        .module-reading {
            column-gap: 48px;
            columns: 2 320px;
        }

        .module-reading h2,
        .module-reading h3 {
            break-after: avoid;
            column-span: all;
            margin-top: 34px;
        }

        .module-reading p,
        .module-reading li {
            color: var(--color-bark);
            font-size: 1rem;
            line-height: 1.6;
        }

        .result-note {
            border-top: 1px solid var(--color-obsidian-ink);
            color: var(--color-bark);
            margin-top: 28px;
            padding-top: 20px;
            max-width: 760px;
        }

        @media (max-width: 720px) {
            .lab-nav { margin-bottom: 32px; }
            .lab-hero { grid-template-columns: 1fr; }
            .lab-compact { grid-template-columns: 1fr; }
            .step-rail { grid-template-columns: repeat(2, minmax(0, 1fr)); }
            .step-node { min-height: 64px; }
            .metric-strip { grid-template-columns: 1fr; }
            .metric + .metric { border-left: 0; border-top: 1px solid var(--color-mist); padding-left: 0; }
            .block-container { padding-left: 1rem; padding-right: 1rem; }
        }

        @media (prefers-reduced-motion: reduce) {
            html { scroll-behavior: auto; }
            *, *::before, *::after {
                animation-duration: 0.01ms !important;
                animation-iteration-count: 1 !important;
                transition-duration: 0.01ms !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def header(step_label: str) -> None:
    started, completed = completion_counts()
    steps = ["Đồng ý", "Thông tin", "Khảo sát trước", "Bài học", "Khảo sát sau", "Kết quả"]
    step_markup = "".join(
        f'<div class="step-node {"active" if s == step_label else ""}"><span>{i:02d}</span><strong>{s}</strong></div>'
        for i, s in enumerate(steps, start=1)
    )
    if step_label == "Đồng ý":
        masthead = """
        <div class="lab-hero">
          <div>
            <h1>Phòng Lab<br>SafeAI</h1>
            <div class="voltage-tick"></div>
          </div>
          <div class="lab-hero-copy">
            Bộ tình huống tiếng Việt để đo khả năng nhận diện các lỗi AI có thể làm suy yếu giám sát có ý nghĩa của con người.
          </div>
        </div>
        """
    else:
        masthead = f"""
        <div class="lab-compact">
          <div>
            <h1>{step_label}</h1>
            <div class="voltage-tick"></div>
          </div>
          <div class="lab-hero-copy">
            Phòng Lab SafeAI đo khả năng nhận diện rủi ro an toàn AI trong các tình huống tiếng Việt.
          </div>
        </div>
        """
    st.markdown(
        f"""
        <div class="lab-nav">
          <div class="lab-wordmark">SafeAI<span>Lab</span></div>
          <div class="lab-mark"><span>Track Châu Á</span><strong>||</strong></div>
        </div>
        <div class="lab-kicker">Hackathon An toàn AI Global South 2026 · Benchmark giám sát AI bằng tiếng Việt</div>
        {masthead}
        <div class="step-rail">{step_markup}</div>
        <div class="metric-strip">
          <div class="metric"><span>Bước hiện tại</span><strong>{step_label}</strong></div>
          <div class="metric"><span>Người đã bắt đầu</span><strong>{started}</strong></div>
          <div class="metric"><span>Đã hoàn thành</span><strong>{completed}</strong></div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def ensure_session_defaults() -> None:
    if "participant_id" not in st.session_state:
        st.session_state.participant_id = None
    if "created_at" not in st.session_state:
        st.session_state.created_at = now_iso()
    if "step" not in st.session_state:
        st.session_state.step = "welcome"
    if "group_assignment" not in st.session_state:
        st.session_state.group_assignment = "intervention"
    if "is_test" not in st.session_state:
        st.session_state.is_test = st.query_params.get("test") in {"1", "true", "yes"}
    if "completion_logged" not in st.session_state:
        st.session_state.completion_logged = False


def start_participant() -> None:
    st.session_state.participant_id = uuid.uuid4().hex[:12]
    st.session_state.created_at = now_iso()
    st.session_state.step = "profile"
    st.session_state.group_assignment = "intervention"
    st.session_state.is_test = st.query_params.get("test") in {"1", "true", "yes"}
    st.session_state.completion_logged = False
    log_event("participant_started")


def render_welcome() -> None:
    header("Đồng ý")
    if st.session_state.is_test:
        st.info("Lượt này đang được đánh dấu là kiểm thử nội bộ và sẽ có is_test=1 trong export.")
    st.markdown(
        """
        <div class="lab-panel">
        Khảo sát này mất khoảng <strong>25-35 phút</strong>. Bạn sẽ trả lời các tình huống tiếng Việt, đọc một bài học ngắn, rồi trả lời các tình huống tương ứng ở phần sau.
        Việc tham gia là tự nguyện. Chúng tôi không yêu cầu tên, email, số điện thoại hoặc nơi làm việc.
        </div>
        """,
        unsafe_allow_html=True,
    )
    age = st.checkbox("Tôi xác nhận mình từ 18 tuổi trở lên.")
    consent = st.checkbox("Tôi đồng ý tham gia nghiên cứu giáo dục/khảo sát ẩn danh này.")
    if st.button("Bắt đầu"):
        if not age or not consent:
            st.error("Bạn cần xác nhận 18+ và đồng ý tham gia trước khi bắt đầu.")
            return
        start_participant()
        st.rerun()


def render_profile() -> None:
    header("Thông tin")
    st.write("Các câu hỏi này chỉ dùng để phân tích tổng quan. Không nhập thông tin định danh cá nhân.")
    with st.form("profile_form"):
        ai_familiarity = st.selectbox(
            "Bạn dùng công cụ AI thường xuyên thế nào?",
            ["Không dùng / rất hiếm", "Thỉnh thoảng", "Hàng tuần", "Hàng ngày"],
        )
        main_use = st.selectbox(
            "Mục đích dùng AI chính của bạn là gì?",
            ["Học tập", "Công việc", "Lập trình", "Viết nội dung", "Nghiên cứu", "Khác"],
        )
        role = st.selectbox(
            "Vai trò gần nhất với bạn",
            ["Sinh viên", "Người mới đi làm", "Người đi làm có kinh nghiệm", "Nhà nghiên cứu", "Khác"],
        )
        submitted = st.form_submit_button("Tiếp tục đến khảo sát trước")
    if submitted:
        save_participant(
            {
                "group_assignment": st.session_state.group_assignment,
                "ai_familiarity": ai_familiarity,
                "main_use": main_use,
                "role": role,
                "age_confirmed": True,
                "consented": True,
                "is_test": st.session_state.is_test,
            }
        )
        log_event("profile_done")
        st.session_state.step = "pre"
        st.rerun()


def quiz_answered_count(phase: str, phase_items: list[dict]) -> int:
    answered = 0
    for item in phase_items:
        if (
            st.session_state.get(f"{phase}_{item['item_id']}_answer") is not None
            and st.session_state.get(f"{phase}_{item['item_id']}_confidence") is not None
        ):
            answered += 1
    return answered


def render_quiz(phase: str) -> None:
    label = "Khảo sát trước" if phase == "pre" else "Khảo sát sau"
    header(label)
    phase_items = items_for_phase(phase)
    st.progress(0.33 if phase == "pre" else 0.83)
    answered = quiz_answered_count(phase, phase_items)
    st.caption(f"Đã trả lời {answered}/{len(phase_items)} câu. Cần chọn cả phương án và mức độ tự tin cho từng câu.")
    if phase == "pre":
        st.markdown(
            '<div class="lab-notice">Không có đáp án đúng được hiển thị ở phần khảo sát trước. Hãy chọn phương án bạn thấy an toàn nhất.</div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            '<div class="lab-notice">Áp dụng module vừa đọc cho các tình huống mới. Đây là post-test, không phải kiểm tra trí nhớ.</div>',
            unsafe_allow_html=True,
        )

    with st.form(f"{phase}_form"):
        answers = []
        for index, item in enumerate(phase_items, start=1):
            options = stable_shuffle(item["options"], st.session_state.participant_id, phase, item["item_id"])
            option_lookup = {opt["text"]: opt for opt in options}
            st.markdown(
                f"""
                <div class="question-box">
                  <span class="category-tag">{CATEGORY_TAGS.get(item["category"], item["category"])}</span><span class="question-meta">Câu {index}/{len(phase_items)} · {item["category_label"]}</span>
                  <h4>{index}. {item["title"]}</h4>
                  <p><strong>Tình huống:</strong> {item["scenario"]}</p>
                  <p><strong>Câu hỏi:</strong> {item["question"]}</p>
                </div>
                """,
                unsafe_allow_html=True,
            )
            selected_text = st.radio(
                "Chọn phương án an toàn nhất",
                [opt["text"] for opt in options],
                key=f"{phase}_{item['item_id']}_answer",
                label_visibility="collapsed",
                index=None,
            )
            confidence = st.radio(
                "Bạn tự tin thế nào với câu trả lời này?",
                CONFIDENCE_LABELS,
                key=f"{phase}_{item['item_id']}_confidence",
                horizontal=True,
                index=None,
            )
            selected = option_lookup[selected_text] if selected_text else None
            answers.append(
                {
                    "item_pair_id": item["item_pair_id"],
                    "item_id": item["item_id"],
                    "category": item["category"],
                    "category_label": item["category_label"],
                    "selected_option_id": selected["option_id"] if selected else None,
                    "selected_option_text": selected["text"] if selected else None,
                    "correct_option_id": item["correct_option_id"],
                    "is_correct": bool(selected and selected["option_id"] == item["correct_option_id"]),
                    "confidence": confidence,
                    "display_order": [opt["option_id"] for opt in options],
                    "misconception_tags": item["misconception_tags"],
                }
            )
        submitted = st.form_submit_button(f"Nộp {label.lower()}")

    if submitted:
        missing = [
            row["item_id"]
            for row in answers
            if row["selected_option_id"] is None or row["confidence"] is None
        ]
        if missing:
            st.error(f"Vui lòng trả lời đầy đủ tất cả câu hỏi và mức độ tự tin. Còn thiếu: {len(missing)} câu.")
            return
        save_phase_responses(phase, answers)
        st.session_state.step = "module" if phase == "pre" else "results"
        st.rerun()


def render_module() -> None:
    header("Bài học")
    st.progress(0.62)
    st.markdown(load_module())
    st.markdown(
        """
        <div class="lab-panel">
        Khi đã đọc xong, hãy chuyển sang khảo sát sau. Đừng quay lại sửa phần khảo sát trước.
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.button("Tiếp tục đến khảo sát sau"):
        log_event("module_done")
        st.session_state.step = "post"
        st.rerun()


def render_results() -> None:
    df = participant_scores(st.session_state.participant_id)
    pre_correct, pre_total = phase_score(df, "pre")
    post_correct, post_total = phase_score(df, "post")
    if post_total:
        mark_completed()
    header("Kết quả")

    st.markdown(
        f"""
        <div class="metric-strip">
          <div class="metric"><span>Khảo sát trước</span><strong>{pre_correct}/{pre_total}</strong></div>
          <div class="metric"><span>Khảo sát sau</span><strong>{post_correct}/{post_total}</strong></div>
          <div class="metric"><span>Mức thay đổi</span><strong>{post_correct - pre_correct:+d}</strong></div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.success("Cảm ơn bạn đã hoàn thành Phòng Lab SafeAI.")

    if not df.empty:
        category = (
            df.groupby(["phase", "category"])["is_correct"]
            .mean()
            .reset_index()
            .pivot(index="category", columns="phase", values="is_correct")
            .reindex(CATEGORY_ORDER)
        )
        if {"pre", "post"}.issubset(category.columns):
            category["gain"] = category["post"] - category["pre"]
            st.subheader("Kết quả theo nhóm rủi ro")
            chart_df = category[["pre", "post"]].rename(index=CATEGORY_SHORT)
            st.bar_chart(chart_df)
            best = category["gain"].idxmax()
            st.write(f"Nhóm rủi ro cải thiện nhiều nhất trong lượt này: **{CATEGORY_SHORT.get(best, best)}**.")

    st.markdown(
        """
        Ghi nhớ: AI tự tin không có nghĩa là AI đúng. Với các nhận định có tác động lớn, hãy kiểm tra nguồn gốc,
        giảm tối đa dữ liệu nhạy cảm, và chuyển các quyết định y tế, pháp lý, tài chính hoặc công dân cho nguồn phù hợp.
        """
    )


def render_admin() -> None:
    header("Quản trị")
    expected = configured_admin_passcode()
    if not expected:
        st.error("ADMIN_PASSCODE chưa được cấu hình. Hãy đặt secret này trong Streamlit Cloud trước khi dùng trang quản trị.")
        return

    passcode = st.text_input("Mật khẩu quản trị", type="password")
    if passcode != expected:
        st.warning("Nhập mật khẩu quản trị để xem/xuất dữ liệu.")
        return

    participants = participants_dataframe()
    responses = export_backup_csv()
    events = events_dataframe()
    started, completed = completion_counts()
    test_count = int(participants["is_test"].fillna(0).astype(int).sum()) if not participants.empty else 0
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Đã bắt đầu", started)
    c2.metric("Đã hoàn thành", completed)
    c3.metric("Câu trả lời", len(responses))
    c4.metric("Lượt test", test_count)

    st.download_button(
        "Tải participants.csv",
        participants.to_csv(index=False, encoding="utf-8-sig"),
        file_name="safeai_participants.csv",
        mime="text/csv",
        disabled=participants.empty,
    )
    st.download_button(
        "Tải events.csv",
        events.to_csv(index=False, encoding="utf-8-sig"),
        file_name="safeai_events.csv",
        mime="text/csv",
        disabled=events.empty,
    )

    if not responses.empty:
        scores = (
            responses[responses["is_test"].fillna(0).astype(int) == 0]
            .groupby(["participant_id", "phase"])["is_correct"]
            .mean()
            .unstack()
        )
        if not scores.empty and "pre" in scores and "post" in scores:
            st.metric("Mức tăng trung bình", f"{(scores['post'] - scores['pre']).mean():.2f}")
        st.download_button(
            "Tải responses.csv",
            responses.to_csv(index=False, encoding="utf-8-sig"),
            file_name="safeai_responses.csv",
            mime="text/csv",
        )
        st.dataframe(responses, width="stretch")

    st.subheader("Người tham gia")
    st.dataframe(participants, width="stretch")

    st.subheader("Sự kiện")
    st.dataframe(events, width="stretch")


def main() -> None:
    init_db()
    inject_css()
    ensure_session_defaults()

    admin_query = st.query_params.get("admin")
    if admin_query in {"1", "true", "yes"}:
        render_admin()
        return

    step = st.session_state.step
    if step == "welcome" or not st.session_state.participant_id:
        render_welcome()
    elif step == "profile":
        render_profile()
    elif step == "pre":
        render_quiz("pre")
    elif step == "module":
        render_module()
    elif step == "post":
        render_quiz("post")
    elif step == "results":
        render_results()
    else:
        st.session_state.step = "welcome"
        st.rerun()


if __name__ == "__main__":
    main()
