# SafeAI Literacy Lab

Vietnamese AI safety literacy pilot for the Global South AI Safety Hackathon 2026 Asia Track.

The app measures whether a short Vietnamese micro-module improves users' ability to recognize AI failure modes that undermine meaningful human oversight: hallucination, overreliance, privacy leakage, prompt injection, synthetic media, and unsafe high-stakes use.

## Stack

- Streamlit UI
- SQLite local storage
- CSV backup/export
- JSON quiz item bank
- pandas/matplotlib analysis

## Run Locally

```powershell
cd "C:\CODE PROJECT 13\global_south_ai_safety_hackathon\safe-ai-literacy-lab"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```

## App Flow

1. Welcome and consent, including 18+ confirmation
2. Short participant profile
3. Pre-test with randomized answer options
4. 8-12 minute micro-module
5. Post-test with matched variants
6. Results and thank-you page
7. Admin export at `?admin=1`

## Data

Runtime data is stored in:

- `data/safeai.db`
- `data/responses_backup.csv`

The committed item bank is:

- `data/quiz_items.json`

The MVP ships with 12 construct-matched item pairs: 2 pairs per category. Add one more pair per category to reach the 18-pair full design.

## Analyze Results

After collecting responses:

```powershell
python analysis/analyze_results.py
```

The script writes:

- `analysis/summary_tables.csv`
- `analysis/figures/overall_pre_post.png`
- `analysis/figures/category_gain.png`
- `analysis/figures/overconfidence_rate.png`

## Research Wording

Use cautious language:

> In this pilot, participants improved on our measured risk-recognition items after a short intervention.

Avoid:

> This proves Vietnamese users can safely oversee AI systems.

