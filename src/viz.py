#!/usr/bin/env python3
"""
Simple static visualization per final run.
Generates runs/<run_id>/graph.png showing service nodes colored by final health.
"""
import sys, os, json
import networkx as nx
import matplotlib.pyplot as plt

def draw(run_dir):
    fname = os.path.join(run_dir, "events.jsonl")
    svcfile = os.path.join(run_dir, "services_snapshot.json")
    if not os.path.exists(fname):
        print("No events.jsonl in", run_dir); return
    # reconstruct last-known health from events file (quick heuristic)
    health = {}
    G = nx.DiGraph()
    # try also load services_snapshot if exists
    if os.path.exists(svcfile):
        with open(svcfile) as f:
            data = json.load(f)
            health = {n: info["health"] for n, info in data.items()}
            for n, info in data.items():
                G.add_node(n)
                for d in info.get("depends_on", []):
                    G.add_edge(d, n)
    else:
        # fallback: build nodes from events
        with open(fname) as f:
            for line in f:
                ev = json.loads(line)
                svc = ev.get("service")
                if svc:
                    G.add_node(svc)
    # if health empty, default to 1.0
    if not health:
        health = {n: 1.0 for n in G.nodes()}
    pos = nx.spring_layout(G, seed=42)
    values = [health.get(n, 1.0) for n in G.nodes()]
    # node color map: use health to set grayscale (darker = worse)
    nx.draw(G, pos, with_labels=True, node_size=900, cmap=plt.cm.gray_r, node_color=values)
    out = os.path.join(run_dir, "graph.png")
    plt.savefig(out, dpi=150)
    print("Saved", out)

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: viz.py runs/<runid>")
    else:
        draw(sys.argv[1])
