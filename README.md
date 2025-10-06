## Quick start

1. Create venv and install:
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt

2. Run simulation (example):
   python src/domino.py run --input sample/services.json --config config/config.yaml --fail service-G

3. Query latest run:
   python src/domino.py query "why is service-A failing?"
   python src/domino.py query "top-impacted"
   python src/domino.py query "last 10 ticks"

4. Run tests:
   pytest -q

5. Visualize last run:
   python src/viz.py runs/<run_id>
