import sys, os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from domino import normalize_services, detect_cycles, Simulator, topo_depths

def test_normalize_array_and_dict():
    arr = [{"name":"A","depends_on":[],"health":1.0},{"name":"B","depends_on":["A"],"health":1.0}]
    d1 = normalize_services(arr)
    assert "A" in d1 and "B" in d1
    dd = {"A":[],"B":["A"]}
    d2 = normalize_services(dd)
    assert "A" in d2 and "B" in d2

def test_cycle_detection():
    arr = [{"name":"X","depends_on":["Y"],"health":1.0},{"name":"Y","depends_on":["X"],"health":1.0}]
    svcs = normalize_services(arr)
    cycles = detect_cycles(svcs)
    assert cycles, "expected a cycle to be detected"

def test_rca_basic():
    arr = [
        {"name": "G", "depends_on": [], "health": 0.99},
        {"name": "E", "depends_on": ["G"], "health": 0.99},
        {"name": "C", "depends_on": ["E"], "health": 0.99},
    ]
    svcs = normalize_services(arr)
    # make threshold high enough so that degradation makes G fail
    cfg = {"ticks": 3, "threshold": 0.95, "alpha": 0.8, "cooldown": 5, "heal_to": 0.8, "seed": 1}
    sim = Simulator(svcs, cfg, fail_node="G")
    sim.run()
    roots_set, ordered = sim.rca()
    # print debug info if fails
    print("roots:", roots_set, "ordered:", ordered)
    assert "G" in ordered
