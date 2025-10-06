import sys, os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from domino import normalize_services, Simulator, load_yaml

import copy
import json

def test_determinism():
    arr = [
        {"name":"A","depends_on":[],"health":1.0},
        {"name":"B","depends_on":["A"],"health":1.0}
    ]
    svcs1 = normalize_services(arr)
    svcs2 = normalize_services(arr)
    cfg = {"ticks":5,"threshold":0.7,"alpha":0.8,"cooldown":1,"heal_to":0.9,"seed":42}
    sim1 = Simulator(svcs1, cfg, fail_node="A")
    sim1.run()
    sim2 = Simulator(svcs2, cfg, fail_node="A")
    sim2.run()
    # compare events.jsonl strings
    e1 = [json.dumps(e.__dict__, sort_keys=True) for e in sim1.events]
    e2 = [json.dumps(e.__dict__, sort_keys=True) for e in sim2.events]
    assert e1 == e2
