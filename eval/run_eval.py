"""Evaluate the interpreter + business decision layer on labelled replies.
Usage: python eval/run_eval.py [dev|holdout|all] [--llm] [--show-failures]"""
from __future__ import annotations
import json
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from bb.config import get_settings
from bb.interpreter import Interpreter, decide, build_interpreter


def load(name):
    names = ["dev", "holdout"] if name == "all" else [name]
    rows = []
    for n in names:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{n}.jsonl")) as f:
            rows += [dict(json.loads(l), set=n) for l in f if l.strip()]
    return rows


def evaluate(rows, interp, threshold=0.7):
    tot = {"action": 0, "plus": 0, "plus_n": 0, "diet": 0, "dnc": 0, "all": 0}
    fails = []
    for r in rows:
        i = interp.interpret(r["text"])
        d = decide(i, threshold)
        ok_action = d.action == r["action"]
        ok_plus = True
        if r["action"] == "ATTEND":
            tot["plus_n"] += 1
            got = i.plus_ones if i.plus_ones is not None else 0
            ok_plus = got == r["plus_ones"]
            tot["plus"] += ok_plus
        ok_diet = (set(x.label for x in i.dietary_requirements) == set(r["dietary"])) if r["action"] == "ATTEND" else True
        ok_dnc = i.do_not_contact == r["dnc"]
        tot["action"] += ok_action
        tot["diet"] += ok_diet
        tot["dnc"] += ok_dnc
        ok = ok_action and ok_plus and ok_diet and ok_dnc
        tot["all"] += ok
        if not ok:
            fails.append((r["text"], r["action"], d.action, r["plus_ones"], i.plus_ones, r["dietary"],
                          [x.label for x in i.dietary_requirements], r["dnc"], i.do_not_contact))
    n = len(rows)
    return {"n": n, "decision_accuracy": tot["action"] / n, "plus_one_accuracy": tot["plus"] / max(1, tot["plus_n"]),
            "dietary_accuracy": tot["diet"] / n, "dnc_accuracy": tot["dnc"] / n, "all_fields_exact": tot["all"] / n}, fails


if __name__ == "__main__":
    which = next((a for a in sys.argv[1:] if a in ("dev", "holdout", "all")), "all")
    interp = build_interpreter(get_settings()) if "--llm" in sys.argv else Interpreter(None)
    for name in (["dev", "holdout"] if which == "all" else [which]):
        res, fails = evaluate(load(name), interp)
        print(f"[{name}] interpreter={interp.name} " + json.dumps({k: (round(v, 3) if isinstance(v, float) else v) for k, v in res.items()}))
        if "--show-failures" in sys.argv:
            for f in fails:
                print("  FAIL", f)
