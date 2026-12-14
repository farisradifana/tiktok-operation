"""Capture every dashboard page (light theme, 1440 wide, full height) into a folder, for the portfolio.

Needs the dashboard running on 127.0.0.1:8501 and Microsoft Edge. Playwright is not a project dependency; run with:
    uv run --no-project --with playwright python scripts/capture_portfolio.py portfolio
Bounded: one try plus one retry per page, 60 s waits. Exit code 1 if any page fails.
"""
import sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1]); OUT.mkdir(exist_ok=True)
BASE = "http://127.0.0.1:8501"
SHOTS = [
    ("01_executive_overview", "/?period=90D"),
    ("02_seller_risk", "/seller-risk?period=90D"),
    ("03_product_compliance", "/product-compliance?period=90D"),
    ("04_investigations", "/investigations?period=90D"),
    ("05_operational_efficiency", "/operations?period=90D"),
    ("06_ai_automation", "/ai-automation?period=90D"),
    ("07_human_review", "/human-review"),
    ("14_ask_the_agents", "/ask-agents"),
    ("08_data_architecture_ontology", "/data-architecture?layer=Ontology"),
    ("09_data_architecture_taxonomy", "/data-architecture?layer=Taxonomy"),
    ("10_data_architecture_knowledge_graph", "/data-architecture?layer=Knowledge+graph"),
    ("11_data_architecture_semantic_model", "/data-architecture?layer=Semantic+model"),
    ("12_data_architecture_semantic_layer", "/data-architecture?layer=Semantic+layer"),
    ("13_data_architecture_metadata", "/data-architecture?layer=Metadata"),
]
ONLY = set(sys.argv[2:])  # optional: capture only these shot names
SHOTS = [s for s in SHOTS if not ONLY or s[0] in ONLY]
fails = []
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light", device_scale_factor=1)
    page = ctx.new_page()
    for name, path in SHOTS:
        ok = False
        for attempt in range(2):
            try:
                page.goto(BASE + path, wait_until="networkidle", timeout=60000)
                page.wait_for_selector('[data-testid="stAppViewContainer"]', timeout=30000)
                deadline = time.time() + 60
                while time.time() < deadline:  # wait until Streamlit finished running
                    if page.locator('[data-testid="stStatusWidget"]').count() == 0 and \
                       page.locator('[data-testid="stSkeleton"]').count() == 0:
                        break
                    time.sleep(0.5)
                time.sleep(3)  # charts settle
                page.set_viewport_size({"width": 1440, "height": 900})
                h = page.evaluate("""() => Math.max(...[...document.querySelectorAll('[data-testid="stMain"], section, [data-testid="stAppViewContainer"]')]
                                     .map(e => e.scrollHeight), document.body.scrollHeight)""")
                page.set_viewport_size({"width": 1440, "height": min(int(h) + 40, 12000)})
                time.sleep(4)  # charts re-layout after resize
                page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
                ok = True; break
            except Exception as e:
                print(name, "attempt", attempt + 1, type(e).__name__)
        print(("OK  " if ok else "FAIL"), name)
        if not ok: fails.append(name)
    b.close()
sys.exit(1 if fails else 0)
