"""Version-aware review decisions. A later publication cannot retroactively approve a review."""
from collections import defaultdict


def evidence(events):
    files, reviews = {}, []
    writers = defaultdict(set)
    last_test, latest = {}, {}
    # Identify revisions by EVENT id in addition to the mutable human version tag.
    # A -> B -> A must not restore the first A's approval, nor may an in-place fix.
    revisions, reviewed_at = {}, {}

    for e in events:
        kind, key = e["kind"], e.get("artifact")
        if not key or kind not in ("artifact", "fix", "test", "review"):
            continue
        item = files.get(key)
        actor, version = e["agent"], e["version"]
        if kind in ("artifact", "fix"):
            if item is None:
                item = files[key] = dict(id=key, path="", task=None, history=[], tests=[],
                                        fixes=[], published=False, retest_needed=False)
            if kind == "artifact":
                item["published"] = True
                item["history"].append(e)
            else:
                item["fixes"].append(e)
            writers[key].add(actor)
            item.update(agent=actor, ts=e["ts"], version=version, task=e.get("task") or item["task"],
                        path=e.get("path") or item["path"])
            revisions[key] = e["id"]
            last_test.pop(key, None)
            latest.pop(key, None)
            continue

        exists = bool(item and item["published"])
        matches = exists and version == item["version"]
        if kind == "test":
            if item:
                item["tests"].append(e)
            if matches:
                last_test[key] = e
                item["retest_needed"] = e["result"] == "fail"
                if e["result"] == "fail":
                    latest.pop(key, None)
            continue

        independent = exists and actor not in writers[key]
        author = item["agent"] if exists else None
        review = dict(id=e["id"], agent=actor, author=author, ts=e["ts"], artifact=key,
                      task=(item["task"] if item else None) or e.get("task"),
                      text=e.get("text") or "", version=version, result=e["result"],
                      independent=independent, current=False, valid=False, reason="")
        reviews.append(review)
        if not exists:
            review["reason"] = "审查时尚未登记产物，不能计为通过"
        elif not matches:
            review["reason"] = "审查版本与当时发布的版本不一致"
        else:
            reviewed_at[review["id"]] = revisions[key]
            if not independent:
                review["reason"] = "审查人参与开发或修复，属于自检"
            elif item["retest_needed"]:
                review["reason"] = "此前测试失败，请先在当前版本通过复测后再审"
            else:
                latest[key] = review

    for review in reviews:
        key = review["artifact"]
        active_revision = reviewed_at.get(review["id"])
        if active_revision is None:
            continue
        review["current"] = active_revision == revisions[key]
        if not review["current"]:
            review["reason"] = "此后发布了产物或修复，旧审查失效"
        elif not review["reason"]:
            if latest.get(key) is not review:
                review["reason"] = "后续已产生新审查或测试失败"
            elif review["result"] != "pass":
                review["reason"] = "独立审查未通过"
            else:
                review["valid"] = True
                review["reason"] = "当前版本已由非开发者独立通过"

    for key, item in files.items():
        decision = latest.get(key)
        item["reviewer"] = decision["agent"] if decision else None
        item["test_result"] = last_test.get(key, {}).get("result")
        item["approved"] = bool(decision and decision["valid"])
        item["verdict"] = ("fail" if item["test_result"] == "fail"
                           else decision["result"] if decision else "pending")
        item["authors"] = sorted(writers[key])
    return list(files.values()), reviews

