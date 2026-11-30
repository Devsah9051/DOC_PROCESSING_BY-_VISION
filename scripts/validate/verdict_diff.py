"""Per-document verdict diff between two corpus_eval JSON files (keys are
sha256 prefixes; no document names). Prints aggregates of what changed and why.

    python scripts/validate/verdict_diff.py before.json after.json
"""
from __future__ import annotations

import json
import sys
from collections import Counter


def diff(before: dict, after: dict) -> dict:
    b, a = before["per_doc"], after["per_doc"]
    changes = Counter()
    rules_gone, rules_new = Counter(), Counter()
    for k in sorted(set(b) & set(a)):
        if b[k]["status"] != a[k]["status"]:
            changes[f"{b[k]['status']} -> {a[k]['status']}"] += 1
            for r in set(b[k]["rules"]) - set(a[k]["rules"]):
                rules_gone[r] += 1
            for r in set(a[k]["rules"]) - set(b[k]["rules"]):
                rules_new[r] += 1
    tiers = Counter(f"{b[k].get('tier')} -> {a[k].get('tier')}" for k in sorted(set(b) & set(a))
                    if b[k].get("tier") != a[k].get("tier"))
    return {"documents": len(set(b) & set(a)), "changed": sum(changes.values()),
            "tier_transitions": dict(tiers),
            "transitions": dict(changes), "rules_removed_in_changed_docs": dict(rules_gone),
            "rules_added_in_changed_docs": dict(rules_new)}


if __name__ == "__main__":
    before, after = (json.load(open(p, encoding="utf-8")) for p in sys.argv[1:3])
    print(json.dumps(diff(before, after), indent=2))
