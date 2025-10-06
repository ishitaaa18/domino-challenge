#!/usr/bin/env python3


import argparse
import json
import os
import random
import yaml
from datetime import datetime
from collections import defaultdict, deque
from dataclasses import dataclass, asdict, field
from typing import Dict, List, Tuple, Set, Optional

# ---------------- Data classes ----------------

@dataclass
class Service:
    name: str
    depends_on: List[str]
    health: float = 1.0
    history: List[float] = field(default_factory=list)

@dataclass
class Event:
    tick: int
    type: str    # ALERT, DEGRADE, HEAL, BLAST, SUGGESTION, WARN
    service: Optional[str]
    payload: dict

# ---------------- helpers ----------------

def mkdirp(p): os.makedirs(p, exist_ok=True)

def load_yaml(path):
    with open(path, "r") as f:
        return yaml.safe_load(f)

def load_json(path):
    with open(path, "r") as f:
        return json.load(f)

def timestamp_id():
    return datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")

# ---------------- graph utilities ----------------

def normalize_services(raw):
    """
    Accept either:
    - array of {"name","depends_on","health"} (original spec)
    - or dict { "service-A": ["dep1", ...], ... }
    Returns dict[name->Service]
    """
    out = {}
    if isinstance(raw, list):
        for item in raw:
            name = item["name"]
            deps = item.get("depends_on", []) or []
            health = float(item.get("health", 1.0))
            out[name] = Service(name=name, depends_on=deps, health=health)
    elif isinstance(raw, dict):
        for name, deps in raw.items():
            out[name] = Service(name=name, depends_on=list(deps or []), health=1.0)
    else:
        raise ValueError("services JSON must be list or dict")
    return out

def build_reverse_adj(services: Dict[str, Service]) -> Dict[str, List[str]]:
    rev = defaultdict(list)
    for s in services.values():
        for u in s.depends_on:
            rev[u].append(s.name)
    return rev

def detect_cycles(services: Dict[str, Service]) -> List[List[str]]:
    # DFS color method to find cycles; return list of cycles (as node lists)
    WHITE, GREY, BLACK = 0, 1, 2
    color = {n: WHITE for n in services}
    parent = {}
    cycles = []

    def dfs(u):
        color[u] = GREY
        for v in services[u].depends_on:
            if v not in services:
                continue
            if color[v] == WHITE:
                parent[v] = u
                dfs(v)
            elif color[v] == GREY:
                # found cycle: backtrack
                cyc = [v]
                cur = u
                while cur != v and cur in parent:
                    cyc.append(cur)
                    cur = parent[cur]
                cyc.append(v)
                cycles.append(list(reversed(cyc)))
        color[u] = BLACK

    for n in services:
        if color[n] == WHITE:
            parent[n] = None
            dfs(n)
    return cycles

def topo_depths(services: Dict[str, Service]) -> Dict[str, int]:
    # Return approximate topological depth (distance from roots)
    indeg = {n: 0 for n in services}
    for s in services.values():
        for u in s.depends_on:
            if u in indeg:
                indeg[s.name] += 1
    q = deque([n for n, d in indeg.items() if d == 0])
    depth = {n: 0 for n in services}
    rev = build_reverse_adj(services)
    while q:
        u = q.popleft()
        for v in rev.get(u, []):
            depth[v] = max(depth[v], depth[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    return depth

# ---------------- Simulator ----------------

class Simulator:
    def __init__(self, services: Dict[str, Service], cfg: dict, fail_node: Optional[str] = None):
        self.services = services
        self.cfg = cfg
        self.ticks = int(cfg.get("ticks", 50))
        self.threshold = float(cfg.get("threshold", 0.7))
        self.alpha = float(cfg.get("alpha", 0.8))
        self.cooldown = int(cfg.get("cooldown", 1))
        self.heal_to = float(cfg.get("heal_to", 0.88))
        self.seed = int(cfg.get("seed", 1337))
        self.rand = random.Random(self.seed)
        self.fail_node = fail_node

        self.rev = build_reverse_adj(self.services)
        self.events: List[Event] = []
        self.failed_at: Dict[str, int] = {}
        self.run_id = timestamp_id()
        self.outdir = os.path.join("runs", self.run_id)
        mkdirp(self.outdir)
        self.cycles = detect_cycles(self.services)
        if self.cycles:
            for cyc in self.cycles:
                self.events.append(Event(-1, "WARN", None, {"msg": "Cycle detected", "cycle": cyc}))

        # precompute topo depths for RCA tie-breaking
        self.depths = topo_depths(self.services)

    # core primitives
    def log(self, tick: int, type_: str, service: Optional[str], payload: dict):
        ev = Event(tick, type_, service, payload)
        self.events.append(ev)

    def clamp(self, v): return max(0.0, min(1.0, float(v)))

    def degrade(self, name: str, delta: float, tick: int, cause: str):
        svc = self.services.get(name)
        if not svc:
            return
        old = svc.health
        svc.health = self.clamp(old - delta)
        self.log(tick, "DEGRADE", name, {"from": old, "to": svc.health, "cause": cause})
        if svc.health < self.threshold and name not in self.failed_at:
            self.failed_at[name] = tick
            self.log(tick, "ALERT", name, {"health": svc.health, "cause": cause})

    def heal(self, tick: int):
        healed = []
        for n, svc in self.services.items():
            if n in self.failed_at and tick - self.failed_at[n] >= self.cooldown:
                old = svc.health
                svc.health = max(svc.health, self.heal_to)
                svc.health = self.clamp(svc.health)
                self.log(tick, "HEAL", n, {"from": old, "to": svc.health})
                if svc.health >= self.threshold and n in self.failed_at:
                    healed.append(n)
                    del self.failed_at[n]
        return healed

    def propagate_from(self, src: str, tick: int):
        """Propagate downstream effects from a single failed node and return impacted nodes list"""
        impacted = set()
        q = deque([src])
        visited = set()
        while q:
            u = q.popleft()
            visited.add(u)
            for d in self.rev.get(u, []):
                if d in visited:
                    continue
                up_health = self.services[u].health
                diff = max(0.0, self.threshold - up_health)
                delta = self.alpha * diff
                if delta > 0:
                    self.degrade(d, delta, tick, cause=u)
                    impacted.add(d)
                    q.append(d)
        return list(impacted)

    def compute_blast_radius(self, failed_node: str) -> List[str]:
        # compute reachable downstream nodes
        visited = set()
        q = deque([failed_node])
        while q:
            u = q.popleft()
            for d in self.rev.get(u, []):
                if d not in visited:
                    visited.add(d)
                    q.append(d)
        return sorted(list(visited))

    def rca(self) -> Tuple[Set[str], List[str]]:
        """
        Root cause analysis:
        - roots: failed nodes that do not have a failed upstream (fail origin)
        - ordered_roots: sort by blast-size desc, then topo depth asc
        """
        failed = {n for n, s in self.services.items() if s.health < self.threshold}
        if not failed:
            return set(), []

        # find roots: a failed node has no failed upstream dependency
        roots = []
        for n in failed:
            upstream_failed = any((u in failed) for u in self.services[n].depends_on if u in self.services)
            if not upstream_failed:
                roots.append(n)

        # if cycles or no roots, fallback: choose failed nodes with largest blast sizes
        if not roots:
            roots = list(failed)

        # compute blast sizes
        blast_sizes = {r: len(self.compute_blast_radius(r)) for r in roots}
        # sort by blast size desc, then depth asc (closer to root)
        ordered = sorted(roots, key=lambda r: (-blast_sizes.get(r, 0), self.depths.get(r, 0)))
        return set(roots), ordered

    # main tick logic
    def tick(self, t: int):
        # 1) initial forced failure at t==0 if requested
        if t == 0 and self.fail_node:
            # initial glitch magnitude chosen deterministically from seed but consistent
            mag = self.rand.uniform(0.2, 0.5)
            self.degrade(self.fail_node, mag, t, cause="initial")
        else:
            # occasional random glitch
            if self.rand.random() < 0.25:
                node = self.rand.choice(list(self.services.keys()))
                mag = self.rand.uniform(0.2, 0.5)
                self.degrade(node, mag, t, cause="random")

        # 2) propagate from every node currently below threshold
        # Note: evaluate snapshot of failed nodes now
        current_failed = [n for n, s in self.services.items() if s.health < self.threshold]
        propagated = {}
        for n in current_failed:
            impacted = self.propagate_from(n, t)
            propagated[n] = impacted
            if impacted:
                self.log(t, "BLAST", n, {"impacted": impacted})

        # 3) healing
        healed = self.heal(t)
        if healed:
            self.log(t, "INFO", None, {"healed": healed})

        # 4) record history
        for s in self.services.values():
            s.history.append(s.health)

    def run(self):
        self.log(-1, "INFO", None, {"msg": f"Run started (seed={self.seed})", "config": self.cfg})
        # run loop with early stop when stable
        for t in range(self.ticks):
            self.tick(t)
            # stop early if no node is below threshold AND no pending failed_at
            if all(s.health >= self.threshold for s in self.services.values()):
                self.log(t, "INFO", None, {"msg": f"All healthy at tick {t}; stopping early"})
                break

        # final RCA & suggestions
        roots_set, ordered = self.rca()
        if ordered:
            self.log(-1, "SUGGESTION", None, {"roots": ordered, "suggestion": f"Remediate {ordered[0]} first"})
            for r in ordered:
                br = self.compute_blast_radius(r)
                self.log(-1, "PRIORITY", r, {"blast_size": len(br), "blast": br})

        self.write_outputs()

    # outputs
    def write_outputs(self):
        # events.jsonl
        jsonl = os.path.join(self.outdir, "events.jsonl")
        txt = os.path.join(self.outdir, "output.log")
        with open(jsonl, "w") as jf, open(txt, "w") as lf:
            for ev in self.events:
                jf.write(json.dumps(asdict(ev)) + "\n")
                # human line
                line = self._human_line(ev)
                lf.write(line + "\n")
        print(f"Logs written to {txt}")

    def _human_line(self, ev: Event) -> str:
        t = ev.tick
        typ = ev.type
        svc = ev.service or ""
        payload = ev.payload
        if typ == "WARN":
            return f"[WARN] {payload.get('msg')} cycle={payload.get('cycle')}"
        if typ == "DEGRADE":
            return f"[DEGRADE] {svc}: {payload.get('from'):.3f} -> {payload.get('to'):.3f} (cause={payload.get('cause')}) at T={t}"
        if typ == "ALERT":
            return f"[ALERT] {svc} fell below threshold ({payload.get('health'):.2f} < {self.threshold}) at T={t}"
        if typ == "BLAST":
            return f"[BLAST] due to {svc} → impacted: {payload.get('impacted')}"
        if typ == "HEAL":
            return f"[HEAL] {svc} -> {payload.get('to'):.2f} at T={t}"
        if typ == "SUGGESTION":
            return f"[SUGGESTION] roots={payload.get('roots')}; {payload.get('suggestion')}"
        if typ == "PRIORITY":
            return f"[PRIORITY] root={svc} blast_size={payload.get('blast_size')} blast={payload.get('blast')}"
        return f"[{typ}] {svc} {payload}"

# ---------------- CLI ----------------

def load_services_file(path: str):
    data = load_json(path)
    # handle both array-of-objects and dict-of-arrays
    return normalize_services(data)

def query_latest_run_dir() -> Optional[str]:
    rdir = "runs"
    if not os.path.exists(rdir):
        return None
    items = sorted(os.listdir(rdir))
    if not items:
        return None
    return os.path.join(rdir, items[-1])

def handle_query(q: str):
    ql = q.lower().strip()
    rdir = query_latest_run_dir()
    if not rdir:
        print("No runs found.")
        return
    log = os.path.join(rdir, "output.log")
    jn = os.path.join(rdir, "events.jsonl")
    with open(log) as f:
        lines = f.readlines()
    events = []
    with open(jn) as f:
        for line in f:
            events.append(json.loads(line))

    if ql.startswith("why is ") and " failing" in ql:
        # extract service name
        name = ql[len("why is "):].split(" failing")[0].strip()
        # find nearest ALERT/PRIORITY mentioning it
        for ev in reversed(events):
            if ev["type"] in ("ALERT", "PRIORITY") and ev.get("service") == name:
                print("→", ev)
                return
        # fallback: print RCA summary
        for ev in events:
            if ev["type"] == "SUGGESTION":
                print(ev)
                return
        print("No direct trace found in latest run.")
        return

    if "top-impacted" in ql or "top impacted" in ql or "top impacted" in ql:
        # compute impact counts from events.jsonl
        counts = defaultdict(int)
        for ev in events:
            if ev["type"] == "ALERT":
                counts[ev["service"]] += 1
            if ev["type"] == "BLAST":
                for s in ev["payload"].get("impacted", []):
                    counts[s] += 1
        for svc, c in sorted(counts.items(), key=lambda x: -x[1])[:30]:
            print(f"{svc}: {c}")
        return

    if ql.startswith("last "):
        # "last 10 ticks"
        try:
            parts = ql.split()
            n = int(parts[1])
        except Exception:
            n = 10
        print("---- last human log lines ----")
        for line in lines[-(n*5):]:
            print(line.strip())
        return

    print("Unknown query. Try:\n  why is <service> failing?\n  top-impacted\n  last N ticks")

def main():
    p = argparse.ArgumentParser(prog="domino")
    sub = p.add_subparsers(dest="cmd")
    runp = sub.add_parser("run")
    runp.add_argument("--input", required=True)
    runp.add_argument("--config", required=True)
    runp.add_argument("--fail", required=False)
    q = sub.add_parser("query")
    q.add_argument("question", nargs="+")
    args = p.parse_args()

    if args.cmd == "run":
        services = load_services_file(args.input)
        cfg = load_yaml(args.config)
        sim = Simulator(services, cfg, fail_node=args.fail)
        sim.run()
        print(f"Run id: {sim.run_id}  — logs in runs/{sim.run_id}")
    elif args.cmd == "query":
        handle_query(" ".join(args.question))
    else:
        p.print_help()

if __name__ == "__main__":
    main()
