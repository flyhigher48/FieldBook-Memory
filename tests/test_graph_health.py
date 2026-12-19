from fieldbook_memory import consolidate, graph_health


def test_health_on_bracket(bracket):
    m = bracket
    r = m.record_assumption("Bracket preload 8 kN", "Bolt preload is 8 kN.", applies_to=["part-bracket-rev-c"],
                            force=True)
    a1 = r.split()[1]
    r = m.record_assumption("Bracket preload 10 kN", "Bolt preload is 10 kN.", applies_to=["part-bracket-rev-c"],
                            force=True)
    a2 = r.split()[1]
    m.link(a1, "contradicts", a2)
    orphan = m.record_decision("Fillet radius for Bracket Rev C stays 3 mm", "Keep the fillet radius at 3 mm.",
                               force=True).split()[1]
    lonely = m.record_decision("Use spreadsheet totals for weight", "Weights come from the spreadsheet.",
                               force=True).split()[1]
    m.add_practice("Name things clearly", "Use clear names.", force=True)
    h = graph_health.check(m)
    assert orphan in h["orphans"] and lonely in h["orphans"]
    assert not any(i.startswith("P-") for i in h["orphans"])           # practices are not orphans
    assert sorted([a1, a2]) in h["conflicts"]
    text = graph_health.render(h)
    assert "Orphans (no links): 2" in text and "Unresolved contradictions: 1" in text
    assert "orphan" in graph_health.summary_line(h)
    sug = graph_health.suggest_links(m, orphan)
    assert sug and sug[0] == {"rel": "applies_to", "to": "part-bracket-rev-c",
                              "why": "its text names this entity"}


def test_consolidation_links_orphan(bracket):
    m = bracket
    orphan = m.record_decision("Fillet radius for Bracket Rev C stays 3 mm", "Keep the fillet radius at 3 mm.",
                               force=True).split()[1]
    out = consolidate.run(m)
    line = next(x for x in out if "link_orphan" in x)
    pid = line.split()[0]
    msg = m.review_decide(pid, "accept")
    assert "Linked" in msg and orphan in msg
    assert orphan not in graph_health.check(m)["orphans"]
    assert any(x["to"] == "part-bracket-rev-c" for x in m.store.get(orphan).links)


def test_hub_without_page_and_unverified(bracket, monkeypatch):
    monkeypatch.setattr(graph_health, "HUB_MIN", 2)
    h = graph_health.check(bracket)
    assert any(x["id"] == "part-bracket-rev-c" and x["page"] == "missing" for x in h["hubs_without_page"])


def test_report_has_health(bracket):
    from fieldbook_memory import ops
    assert "## Graph health" in ops.report(bracket)
