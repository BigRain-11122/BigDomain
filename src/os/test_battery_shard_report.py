"""Battery suite for tools/battery_shard_report.py - AC-BSRB1..AC-BSRB12.

The eight criteria of the tool (AC-BSR1..AC-BSR8) were pinned in
src/os/backlog.md at R2799/R2800, BEFORE the tool existed.  The tool shipped
with its own --check and --control and NO row in src/sandbox/reconcile_all.py,
so for two windows the face that decides whether six families are green was
graded only by the run that rendered it.  The guard shape below
(AC-BSRB1..AC-BSRB8, pinned in src/os/backlog.md at R2801 BEFORE this file
existed) puts those eight under a battery row.

Scope, stated honestly: this suite never runs a real family.  A family is tens
of seconds of child processes and the R2800 six-family measurement already
stands as that evidence.  AC-BSRB10 (R3081) added ONE one-suite real leg
(os-debt-gate, ~1s) because a synthetic-only fixture is what let the reader go
stale while this suite stayed green; everything else is graded through the real
functions with synthetic streams in a PRIVATE world under the
system temp directory, which is removed before the run ends.

Every check is read-only against the repo: the landed report pair, the tool and
the registry are stat-signed before and after.

Source discipline: pure ASCII, stdlib only, no clock, no network, no shell.
"""
import contextlib
import copy
import datetime
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "tools")
TOOL = os.path.join(TOOLS, "battery_shard_report.py")
SHARD = os.path.join(TOOLS, "battery_shard.py")
REGISTRY = os.path.join(ROOT, "src", "sandbox", "reconcile_all.py")
PAIR_JSON = os.path.join(ROOT, "preview", "battery-shard-report.json")
PAIR_HTML = os.path.join(ROOT, "preview", "battery-shard-report.html")

FAILS = []
CHECKS = []


def ok(name, cond, detail=""):
    CHECKS.append(name)
    if cond:
        print("  | PASS %s %s" % (name, detail))
    else:
        FAILS.append(name)
        print("  | FAIL %s %s" % (name, detail))


def read_text(path):
    with io.open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def stat_sig(path):
    if not os.path.exists(path):
        return ("absent", 0, "")
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        digest.update(fh.read())
    return (os.path.getsize(path), os.path.getmtime(path),
            digest.hexdigest()[:16])


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stream(reg_suites, reg_crit, rows, close, legacy=False, unchecked=0,
           timeout_labels=()):
    """Build runner stdout.

    AC-BSRB10 (R3081): the default is the SHIPPED row shape - detail= on every
    row, an optional timeout=yes tail, and the closing row's crit_checked /
    crit_unchecked fields. This fixture used to be built from the PRE-R2919
    shape, which is exactly why the report reader could go stale for many
    rounds with this suite still green. legacy=True keeps the old shapes only
    for the backward-compatibility arm.
    """
    sel = sum(1 for r in rows)
    crit = sum(int(r[5]) for r in rows)
    lines = ["SHARD scope=SHARD registry_suites=%d registry_criteria=%d "
             "selected=%d selected_criteria=%d"
             % (reg_suites, reg_crit, sel, crit)]
    for label, rc, passed, failed, suite, crits, secs in rows:
        if legacy:
            lines.append("SHARD row %s rc=%d pass=%d fail=%d suite=%s "
                         "crit=%d %.1fs"
                         % (label, rc, passed, failed, suite, crits, secs))
            continue
        lines.append("SHARD row %s rc=%d pass=%d fail=%d detail=yes suite=%s "
                     "crit=%d %.1fs%s"
                     % (label, rc, passed, failed, suite, crits, secs,
                        " timeout=yes" if label in timeout_labels else ""))
    rc, executed, green, elapsed = close
    if legacy:
        lines.append("SHARD rc=%d scope=SHARD selected=%d executed=%d green=%d "
                     "criteria=%d crit_mismatch=0 elapsed=%.1fs"
                     % (rc, sel, executed, green, crit, elapsed))
    else:
        lines.append("SHARD rc=%d scope=SHARD selected=%d executed=%d green=%d "
                     "criteria=%d crit_mismatch=0 elapsed=%.1fs "
                     "crit_checked=%d crit_unchecked=%d"
                     % (rc, sel, executed, green, crit, elapsed,
                        sel - unchecked, unchecked))
    return "\n".join(lines) + "\n"


GREEN_ROWS = (("probe-a", 0, 3, 0, "SUITE PASS 3/3", 3, 0.1),
              ("probe-b", 0, 2, 0, "SUITE PASS 2/2", 2, 0.2))
RED_ROWS = (("probe-a", 0, 3, 0, "SUITE PASS 3/3", 3, 0.1),
            ("probe-c", 1, 0, 2, "SUITE FAIL 0/2", 2, 0.2))


def main():
    bsr = load("bsr_under_test", TOOL)
    sys.path.insert(0, TOOLS)
    import battery_shard as shard

    src_tool = read_text(TOOL)
    sig_pair = (stat_sig(PAIR_JSON), stat_sig(PAIR_HTML))
    sig_tool = stat_sig(TOOL)
    sig_reg = stat_sig(REGISTRY)

    # AC-BSRB1 - registry-by-import, re-derived by this suite's own loop.
    rows, _base, _cap, _ov = shard.registry()
    n_suites = len(rows)
    n_crit = sum(int(r[2]) for r in rows)
    mine = {}
    for prefix, key, _guards in bsr.FAMILIES:
        picked = [r for r in rows if str(r[0]).startswith(prefix)]
        mine[key] = (len(picked), sum(int(r[2]) for r in picked))
    got = bsr.expected_from_registry()
    lit_guard = [n for n in (n_suites, n_crit)
                 if re.search(r"(?<![0-9])%d(?![0-9])" % n, src_tool)]
    ok("AC-BSRB1",
       (got[0], got[1]) == (n_suites, n_crit) and got[2] == mine
       and not lit_guard,
       "suites=%d criteria=%d families=%d exp_equal=%s literals=%d"
       % (n_suites, n_crit, len(mine), got[2] == mine, len(lit_guard)))

    # AC-BSRB2 - the parse IS the only source; a bad stream is refused.
    text = stream(700, 5000, GREEN_ROWS, (0, 2, 2, 1.5))
    fam = bsr.parse_family("probe", "probe-", "guards", 0, text)
    rows_ok = len(fam["suites"]) == 2
    if rows_ok:
        first = fam["suites"][0]
        rows_ok = (first["label"] == "probe-a" and first["rc"] == 0
                   and first["pass"] == 3 and first["fail"] == 0
                   and first["crit"] == 3)
    nums_ok = (fam["registry_suites"] == 700 and fam["registry_criteria"] == 5000
               and fam["selected"] == 2 and fam["selected_criteria"] == 5
               and fam["green"] == 2 and fam["executed"] == 2
               and fam["crit_mismatch"] == 0)
    red_fam = bsr.parse_family("probe", "probe-", "g", 1,
                              stream(700, 5000, RED_ROWS, (2, 2, 1, 2.0)))
    red_ok = red_fam["red"] == ["probe-c"]
    bad = bsr.parse_family("probe", "probe-", "g", 2, "no rows here\n")
    bad_ok = (bad["parse"] == "refused" and bad["selected"] == 0
              and bad["green"] == 0 and bool(bad["reason"]))
    crlf = bsr.parse_family("probe", "probe-", "g", 0,
                            text.replace("\n", "\r\n"))
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    crlf_ok = (crlf["parse"] == "refused"
               and bsr.parse_family("p", "p-", "g", 0, norm)["parse"] == "ok")
    ok("AC-BSRB2", rows_ok and nums_ok and red_ok and bad_ok and crlf_ok,
       "rows=%s nums=%s red=%s refused=%s crlf_refused=%s"
       % (rows_ok, nums_ok, red_ok, bad_ok, crlf_ok))

    # AC-BSRB3 - registry continuity: disagreement is fatal and writes nothing.
    world = tempfile.mkdtemp(prefix="bsr_suite_")
    preview = os.path.join(world, "preview")
    os.makedirs(preview)
    for name in ("index.html", "lobby-session-trace.html",
                 "ledger-reconcile-face.html"):
        with open(os.path.join(preview, name), "wb") as fh:
            fh.write(b"x\n")
    keep = (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
            bsr.OUT_HTML)
    bsr.PREVIEW = preview
    bsr.OUT_JSON = os.path.join(preview, "battery-shard-report.json")
    bsr.OUT_HTML = os.path.join(preview, "battery-shard-report.html")
    drift_msg = ""
    drift_early = False
    try:
        bsr.FAMILIES = (("pa-", "fam-a", "a"), ("pb-", "fam-b", "b"))
        bsr.run_family = lambda prefix: (
            (0, stream(700, 5000, GREEN_ROWS, (0, 2, 2, 1.0)))
            if prefix == "pa-"
            else (0, stream(701, 5000, GREEN_ROWS, (0, 2, 2, 1.0))))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                bsr.measure()
        except bsr.Refuse as exc:
            drift_msg = str(exc)
        drift_early = (sorted(os.listdir(preview)) ==
                       sorted(["index.html", "lobby-session-trace.html",
                               "ledger-reconcile-face.html"]))
    finally:
        bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON, bsr.OUT_HTML = keep
    ok("AC-BSRB3",
       "E_REGISTRY_DRIFT" in drift_msg and drift_early,
       "named=%s no_write=%s" % (bool(drift_msg), drift_early))

    # Build one coherent payload in the private world: family A green, family B
    # red, and a third family whose stream cannot be parsed at all.
    keep = (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
            bsr.OUT_HTML)
    bsr.PREVIEW = preview
    bsr.OUT_JSON = os.path.join(preview, "battery-shard-report.json")
    bsr.OUT_HTML = os.path.join(preview, "battery-shard-report.html")
    bsr.FAMILIES = (("pa-", "fam-a", "a"), ("pb-", "fam-b", "b"),
                    ("pc-", "fam-c", "c"))
    canned = {"pa-": (0, stream(700, 5000, GREEN_ROWS, (0, 2, 2, 1.0))),
              "pb-": (2, stream(700, 5000, RED_ROWS, (2, 2, 1, 2.0))),
              "pc-": (2, "garbage stream\n")}
    bsr.run_family = lambda prefix: canned[prefix]
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            payload = bsr.measure()
        html = bsr.render_html(payload)
        jtext = bsr.dumps(payload)

        # AC-BSRB4 - red is red, and an unparsable family cannot read green.
        red_named = payload["verdict"] == "RED"
        tot = payload["totals"]
        counts_ok = (tot["red_families"] == 2 and tot["green_families"] == 1
                     and tot["families"] == 3)
        red_row = ("<td class=\"red\">RED</td>" in html)
        refused_row = "fam-c" in html
        ok("AC-BSRB4",
           red_named and counts_ok and red_row and refused_row,
           "verdict=%s red=%d green=%d row_red=%s fam_c=%s"
           % (payload["verdict"], tot["red_families"],
              tot["green_families"], red_row, refused_row))

        # AC-BSRB5 - fixed point plus every total as arithmetic.
        bsr.write_atomic(bsr.OUT_JSON, jtext)
        bsr.write_atomic(bsr.OUT_HTML, html)
        back_json = read_text(bsr.OUT_JSON)
        back_html = read_text(bsr.OUT_HTML)
        exp = {f["key"]: (f["selected"], f["selected_criteria"])
               for f in payload["families"]}
        clean = bsr.check_payload(payload, back_html, back_json, 700, 5000, exp)
        tampered = []

        def reddens(token, mutate):
            bad = copy.deepcopy(payload)
            mutate(bad)
            fails = bsr.check_payload(bad, bsr.render_html(bad), bsr.dumps(bad),
                                      700, 5000, exp)
            # the shipped do_control matches by PREFIX (the tool appends
            # ":<family>" to drift tokens), so the same law is used here
            if any(f.startswith(token) for f in fails):
                tampered.append(token)
            return fails

        reddens("E_REGISTRY_DRIFT",
                lambda p: p["registry"].__setitem__("suites", 701))
        reddens("E_TOTALS_UNCOVERED",
                lambda p: p["totals"].__setitem__(
                    "uncovered_suites", p["totals"]["uncovered_suites"] + 1))
        reddens("E_TOTALS_COVER",
                lambda p: p["totals"].__setitem__(
                    "cover_pct", float(p["totals"]["cover_pct"]) + 1.0))
        reddens("E_TOTALS_RED",
                lambda p: p["totals"].__setitem__("red_families", 0))
        drift_fails = reddens(
            "E_REGISTRY_DRIFT",
            lambda p: p["families"][0].__setitem__(
                "selected_criteria", p["families"][0]["selected_criteria"] + 7))
        verdict_fails = reddens(
            "E_VERDICT", lambda p: p.__setitem__("verdict", "PASS"))
        ok("AC-BSRB5",
           clean == [] and len(tampered) == 6
           and back_json == jtext and back_html == html,
           "clean=%d tampered=%d json_eq=%s html_eq=%s"
           % (len(clean), len(tampered), back_json == jtext, back_html == html))

        # AC-BSRB7 - the controls are load-bearing and do not cross-fire.
        def has(fails, token):
            return any(f.startswith(token) for f in fails)

        ok("AC-BSRB7",
           has(drift_fails, "E_REGISTRY_DRIFT")
           and not has(drift_fails, "E_VERDICT")
           and has(verdict_fails, "E_VERDICT")
           and not has(verdict_fails, "E_REGISTRY_DRIFT"),
           "drift_named=%s verdict_named=%s cross=%s"
           % (has(drift_fails, "E_REGISTRY_DRIFT"),
              has(verdict_fails, "E_VERDICT"),
              (has(drift_fails, "E_VERDICT")
               or has(verdict_fails, "E_REGISTRY_DRIFT"))))

        # AC-BSRB6 - offline, scope honest, links on disk.
        nb = payload["not_the_battery"]
        links_ok = all(os.path.isfile(os.path.join(bsr.PREVIEW, n))
                       for n in bsr.LINKS)
        ok("AC-BSRB6",
           ("http://" not in html and "https://" not in html)
           and "\u5206\u7247\uff0c\u4e0d\u662f\u5168\u91cf\u7535\u6c60" in nb
           and tot["uncovered_suites"] == 700 - tot["selected"]
           and links_ok,
           "http=0 scope_note=True uncovered=%d links=%s"
           % (tot["uncovered_suites"], links_ok))

        # AC-BSRB8 - the two family-set laws, each reddenable on its own.
        overlap_tok, dup_tok, typed_tok, absent_tok = [], [], [], []
        try:
            bsr.FAMILIES = (("pa-", "fam-a", "a"), ("pa-x-", "fam-b", "b"))
            p2 = copy.deepcopy(payload)
            p2["families"] = [f for f in p2["families"] if f["key"] != "fam-c"]
            p2["families"][1]["key"] = "fam-b"
            t2 = bsr.dumps(p2)
            h2 = bsr.render_html(p2)
            e2 = {f["key"]: (f["selected"], f["selected_criteria"])
                  for f in p2["families"]}
            overlap_tok = bsr.check_payload(p2, h2, t2, 700, 5000, e2)
        finally:
            bsr.FAMILIES = (("pa-", "fam-a", "a"), ("pb-", "fam-b", "b"),
                            ("pc-", "fam-c", "c"))
        try:
            bsr.FAMILIES = (("pa-", "same", "a"), ("pb-", "same", "b"))
            p3 = copy.deepcopy(payload)
            p3["families"] = [f for f in p3["families"] if f["key"] != "fam-c"]
            p3["families"][0]["key"] = "same"
            p3["families"][1]["key"] = "same"
            t3 = bsr.dumps(p3)
            h3 = bsr.render_html(p3)
            e3 = {"same": (p3["families"][0]["selected"],
                           p3["families"][0]["selected_criteria"])}
            dup_tok = bsr.check_payload(p3, h3, t3, 700, 5000, e3)
        finally:
            bsr.FAMILIES = (("pa-", "fam-a", "a"), ("pb-", "fam-b", "b"),
                            ("pc-", "fam-c", "c"))
        typed_tok = bsr.check_payload(
            payload, html.replace("3 \u65cf", "\u4e09\u65cf"), jtext, 700, 5000,
            exp)
        absent_tok = bsr.check_payload(
            payload, html.replace("3 \u65cf", "  "), jtext, 700, 5000, exp)
        honest = bsr.check_payload(payload, html, jtext, 700, 5000, exp)
        ok("AC-BSRB8",
           has(overlap_tok, "E_FAMILY_PREFIX_OVERLAP")
           and has(dup_tok, "E_FAMILY_KEY_DUP")
           and has(typed_tok, "E_TYPED_FAMILY_COUNT")
           and has(absent_tok, "E_FAMILY_COUNT_ABSENT")
           and not [f for f in honest if f.startswith("E_FAMILY")],
           "overlap=%s dup=%s typed=%s absent=%s clean_no_family=%s"
           % (has(overlap_tok, "E_FAMILY_PREFIX_OVERLAP"),
              has(dup_tok, "E_FAMILY_KEY_DUP"),
              has(typed_tok, "E_TYPED_FAMILY_COUNT"),
              has(absent_tok, "E_FAMILY_COUNT_ABSENT"),
              not [f for f in honest if f.startswith("E_FAMILY")]))

        # AC-BSRB11 (R3082 pin): the unchecked face must reach the page from
        # the same single source as json totals, and a family whose leg never
        # declared the field must print the word, not a measured zero.
        unchecked_sum = sum(f.get("crit_unchecked", 0)
                            for f in payload["families"])
        seen_sum = sum(f.get("crit_unchecked_seen", 0)
                       for f in payload["families"])
        tot_ok = (tot["crit_unchecked"] == unchecked_sum
                  and tot["crit_unchecked_seen"] == seen_sum)
        page_total = ("\u672a\u6bd4\u8f83\u5224\u636e %d\uff08%d/%d \u65cf"
                      "\u5df2\u7533\u62a5\uff09"
                      % (tot["crit_unchecked"], tot["crit_unchecked_seen"],
                         tot["families"]))
        page_ok = page_total in html
        fam_c = [f for f in payload["families"] if f["key"] == "fam-c"][0]
        seen0_ok = (fam_c["crit_unchecked_seen"] == 0
                    and bsr.unchecked_cell(fam_c) == "\u672a\u7533\u62a5"
                    and html.count("<td class=\"n\">\u672a\u7533\u62a5</td>") == 1)
        nz = copy.deepcopy(payload)
        nz["families"][0]["crit_unchecked"] = 3
        nz["families"][0]["crit_unchecked_seen"] = 1
        nz["totals"]["crit_unchecked"] = 3 + sum(
            f.get("crit_unchecked", 0) for f in nz["families"][1:])
        nz_html = bsr.render_html(nz)
        nz_ok = (bsr.unchecked_cell(nz["families"][0]) == "3"
                 and "<td class=\"n\">3</td>" in nz_html
                 and ("\u672a\u6bd4\u8f83\u5224\u636e %d"
                      % nz["totals"]["crit_unchecked"]) in nz_html)
        page_tamper = bsr.check_payload(
            payload,
            html.replace("\u672a\u6bd4\u8f83\u5224\u636e %d"
                         % tot["crit_unchecked"],
                         "\u672a\u6bd4\u8f83\u5224\u636e %d"
                         % (tot["crit_unchecked"] + 9)),
            jtext, 700, 5000, exp)
        tb = copy.deepcopy(payload)
        tb["totals"]["crit_unchecked"] = 9
        totals_tamper = bsr.check_payload(tb, bsr.render_html(tb),
                                          bsr.dumps(tb), 700, 5000, exp)
        ok("AC-BSRB11",
           tot_ok and page_ok and seen0_ok and nz_ok
           and has(page_tamper, "E_PAGE_UNCHECKED")
           and has(totals_tamper, "E_TOTALS_UNCHECKED"),
           "tot=%s page=%s seen0=%s nonzero=%s page_tamper=%s tot_tamper=%s"
           % (tot_ok, page_ok, seen0_ok, nz_ok,
              has(page_tamper, "E_PAGE_UNCHECKED"),
              has(totals_tamper, "E_TOTALS_UNCHECKED")))

        # AC-BSRB12 (R3352): pass/fail count rows that START with PASS/FAIL,
        # so a suite that prints ONE summary row has no such rows at all - its
        # zero is emptiness, not a measurement, and a bare 0 beside
        # `suite=PASS 55/55` reads as a contradiction. detail=none prints the
        # word, detail=yes keeps its numbers, and a payload written BEFORE the
        # field existed keeps its numbers too (never re-read retroactively).
        bare_text = ("SHARD scope=SHARD registry_suites=1 registry_criteria=2 "
                     "selected=2 selected_criteria=2\n"
                     "SHARD row probe-bare rc=0 pass=0 fail=0 detail=none "
                     "suite=PASS 55/55 crit=6 0.4s\n"
                     "SHARD row probe-full rc=0 pass=1 fail=0 detail=yes "
                     "suite=PASS 1/1 crit=1 0.1s\n"
                     "SHARD rc=0 scope=SHARD selected=2 executed=2 green=2 "
                     "criteria=2 crit_mismatch=0 elapsed=0.5s "
                     "crit_checked=2 crit_unchecked=0\n")
        bare_fam = bsr.parse_family("probe", "probe-", "g", 0, bare_text)
        det_ok = [(r.get("label"), r.get("detail"))
                  for r in bare_fam.get("suites", [])] == [
                      ("probe-bare", "none"), ("probe-full", "yes")]
        det_payload = copy.deepcopy(payload)
        det_payload["families"][0]["suites"] = bare_fam.get("suites", [])
        det_html = bsr.render_html(det_payload)
        bare_row = [chunk for chunk in det_html.split("<tr>")
                    if "probe-bare" in chunk]
        full_row = [chunk for chunk in det_html.split("<tr>")
                    if "probe-full" in chunk]
        bare_ok = (len(bare_row) == 1
                   and ("<td class=\"n\">\u672a\u7533\u62a5</td>"
                        "<td class=\"n\">\u672a\u7533\u62a5</td>")
                   in bare_row[0])
        full_ok = (len(full_row) == 1
                   and "<td class=\"n\">1</td><td class=\"n\">0</td>"
                   in full_row[0])
        pre_field = copy.deepcopy(det_payload)
        pre_field["families"][0]["suites"] = [
            {"label": "probe-old", "rc": 0, "pass": 0, "fail": 0,
             "suite": "PASS 55/55", "crit": 6, "elapsed_s": 0.4}]
        legacy_num_ok = ("<td class=\"n\">0</td><td class=\"n\">0</td>"
                         in bsr.render_html(pre_field))
        ok("AC-BSRB12", det_ok and bare_ok and full_ok and legacy_num_ok,
           "detail=%s bare=%s full=%s prefield_number=%s"
           % (det_ok, bare_ok, full_ok, legacy_num_ok))
    finally:
        bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON, bsr.OUT_HTML = keep
        shutil.rmtree(world, ignore_errors=True)

    # AC-BSRB2b / AC-BSRB7 - the repo is read-only for this suite and both
    # sources stay pure.
    src_mine = read_text(os.path.abspath(__file__))
    untouched = (sig_pair == (stat_sig(PAIR_JSON), stat_sig(PAIR_HTML))
                 and sig_tool == stat_sig(TOOL)
                 and sig_reg == stat_sig(REGISTRY))
    # needles are assembled from fragments so this file cannot match itself -
    # the same self-match trap the fleet process probes hit.
    needles = ("import soc" + "ket", "urllib.re" + "quest",
               "http.cli" + "ent", "import req" + "uests",
               "os.sys" + "tem", "shell=" + "True")
    banned = [n for n in needles if n in src_tool or n in src_mine]
    ascii_ok = all(ord(ch) < 128 for ch in src_mine)
    ok("AC-BSRB6b", untouched, "pair_tool_registry_unchanged=%s" % untouched)
    ok("AC-BSRB7b", not banned and ascii_ok,
       "banned=%d ascii=%s" % (len(banned), ascii_ok))

    # ---- AC-BSRB10 (R3081 pin): the reader must read the row the writer ships.
    # This is the arm that would have caught the staleness: the fixture now
    # carries detail=/timeout=yes and the closing row's crit_checked /
    # crit_unchecked, and one arm runs a REAL shipped leg end to end.
    shipped = stream(733, 5965, GREEN_ROWS, (0, 2, 2, 1.5), unchecked=1,
                     timeout_labels=("probe-b",))
    fam = bsr.parse_family("probe", "probe-", "g", 0, shipped)
    today_ok = (fam["parse"] == "ok" and len(fam["suites"]) == 2
                and fam["crit_unchecked"] == 1
                and fam["crit_unchecked_seen"] == 1
                and fam["crit_mismatch"] == 0)
    old = stream(733, 5965, GREEN_ROWS, (0, 2, 2, 1.5), legacy=True)
    fam_old = bsr.parse_family("probe", "probe-", "g", 0, old)
    legacy_ok = (fam_old["parse"] == "ok" and len(fam_old["suites"]) == 2
                 and fam_old["crit_unchecked"] == 0
                 and fam_old["crit_unchecked_seen"] == 0)
    timeout_row = fam["suites"][1] if len(fam["suites"]) > 1 else {}
    timeout_ok = (timeout_row.get("label") == "probe-b"
                  and timeout_row.get("crit") == 2
                  and timeout_row.get("pass") == 2)
    proc = subprocess.run([sys.executable, SHARD, "--exact", "os-debt-gate"],
                          cwd=ROOT, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT)
    real_out = proc.stdout.decode("utf-8", "replace")
    real_out = real_out.replace("\r\n", "\n").replace("\r", "\n")
    fam_real = bsr.parse_family("real", "os-debt-gate", "g", proc.returncode,
                                real_out)
    real_ok = (fam_real["parse"] == "ok" and fam_real["executed"] == 1
               and fam_real["crit_unchecked_seen"] == 1
               and fam_real["green"] == 1)
    ok("AC-BSRB10",
       today_ok and legacy_ok and timeout_ok and real_ok,
       "today=%s legacy=%s timeout=%s real=%s(%s)"
       % (today_ok, legacy_ok, timeout_ok, real_ok, fam_real["parse"]))

    # ---- AC-BSRB13 (R3524 pin): landing this board pair and re-deriving the
    # CEO face are ONE write, and the order is measured from source positions
    # rather than promised by a comment. R3523 measured the defect: a detached
    # landing aged the export face in place and three suites reddened.
    def face_order(src):
        """R3524 law, re-read at R3651.

        Two calls now exist: a pre-apply that runs before any family (the
        R3651 order law) and the post-apply this arm was pinned for. The face
        graded here is the LAST one, so the control stays alive: a world where
        only the pre-apply survives must read 'before', and a world with
        neither must read 'absent'.
        """
        land = src.find("write_atomic(OUT_HTML, html_text)")
        call = src.rfind("= refresh_export_face()")
        if land < 0 or call < 0:
            return "absent"
        return "after" if call > land else "before"

    call_line = "        face_ok, face_note, face = refresh_export_face()\n"

    def drop_call(src, which):
        idx = src.rfind(call_line) if which == "last" else src.find(call_line)
        if idx < 0:
            return src
        return src[:idx] + src[idx + len(call_line):]

    real_order = face_order(src_tool)
    moved_order = face_order(drop_call(src_tool, "last"))
    cut = src_tool.replace(call_line, "")
    cut_order = face_order(cut)
    coupling_ok = (real_order == "after" and moved_order == "before"
                   and cut_order == "absent"
                   and "ER.write(ROOT, stamp, corpus=" in src_tool)

    # Behaviour: the tool must DELEGATE to the shipped writer, once, with the
    # repo root and a pinned ISO-8601 stamp, and carry its verdict back out.
    class _FakeER(object):
        datetime = datetime
        TZ = datetime.timezone.utc

        @staticmethod
        def write(repo, stamp, corpus=None):
            fake_calls.append((repo, stamp))
            return (True, {"latest": "preview/probe.html (1B) + "
                                     "preview/probe.json (1B)"},
                    {"gate": "CURRENT", "bytes": 12})

    class _RefuseER(object):
        datetime = datetime
        TZ = datetime.timezone.utc

        @staticmethod
        def write(repo, stamp, corpus=None):
            raise ValueError("E_EXPR_UNPROVEN the face cannot be judged "
                             "face=WRITTEN code=E_EXP_BAD_TS")

    fake_calls = []
    keep_er = sys.modules.get("export_round")
    try:
        sys.modules["export_round"] = _FakeER
        face_ok, face_note, face_proof = bsr.refresh_export_face()
    finally:
        if keep_er is None:
            sys.modules.pop("export_round", None)
        else:
            sys.modules["export_round"] = keep_er
    one_call = len(fake_calls) == 1
    stamp = fake_calls[0][1] if one_call else ""
    shape_ok = bool(re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
                             r"\+00:00$", stamp))
    delegate_ok = (face_ok is True and face_note == ""
                   and one_call and fake_calls[0][0] == ROOT
                   and shape_ok
                   and face_proof.get("latest", "").startswith("preview/probe")
                   and face_proof.get("bytes") == 12)
    keep_er = sys.modules.get("export_round")
    try:
        sys.modules["export_round"] = _RefuseER
        refused_ok, refused_note, _p = bsr.refresh_export_face()
    finally:
        if keep_er is None:
            sys.modules.pop("export_round", None)
        else:
            sys.modules["export_round"] = keep_er
    refuse_ok = (refused_ok is False
                 and "E_BSR_FACE_REFUSED" in refused_note
                 and "E_EXPR_UNPROVEN" in refused_note)
    ok("AC-BSRB13", coupling_ok and delegate_ok and refuse_ok,
       "order=%s moved=%s cut=%s delegate=%s refuse=%s"
       % (real_order, moved_order, cut_order, delegate_ok, refuse_ok))

    # ---- AC-BSRU1..AC-BSRU4 (R3636 pin): an unknown flag is refused BEFORE
    # the measure-and-write rollout. R3636 measured the live defect: --help and
    # the typo --chek each called measure() once, which launches the whole
    # battery; one real window lost five minutes to it before being cancelled.
    def pair_sig(path):
        with io.open(path, "rb") as fh:
            data = fh.read()
        return (len(data), hashlib.sha256(data).hexdigest()[:16],
                os.path.getmtime(path))

    pair_before = (pair_sig(PAIR_JSON), pair_sig(PAIR_HTML))

    class _Trap(object):
        def __init__(self):
            self.calls = 0

        def __call__(self, *a, **k):
            self.calls += 1
            raise RuntimeError("MEASURE-CALLED")

    forced = []
    real_measure = bsr.measure
    try:
        for argv in (["x", "--help"], ["x", "-h"], ["x", "--chek"],
                     ["x", "--Write"]):
            trap = _Trap()
            bsr.measure = trap
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    rc = bsr.main(argv)
            except RuntimeError:
                rc = "MEASURED"
            forced.append((argv[-1], rc, trap.calls, buf.getvalue()))
    finally:
        bsr.measure = real_measure
    pair_after = (pair_sig(PAIR_JSON), pair_sig(PAIR_HTML))

    def flag_row(tag):
        return [r for r in forced if r[0] == tag][0]

    help_ok = (flag_row("--help")[1] == 0 and flag_row("-h")[1] == 0
               and all(flag_row(t)[2] == 0 for t in ("--help", "-h"))
               and all("usage:" in flag_row(t)[3] for t in ("--help", "-h")))
    bad_tags = ("--chek", "--Write")
    bad_ok = all(flag_row(t)[1] == 2 and flag_row(t)[2] == 0
                 and "usage:" in flag_row(t)[3]
                 and "E_BSR_ARGS" in flag_row(t)[3] for t in bad_tags)
    ok("AC-BSRU1", help_ok and bad_ok and pair_before == pair_after,
       "help=%s bad=%s trap_calls=%d page_still=%s"
       % (help_ok, bad_ok, sum(r[2] for r in forced),
          pair_before == pair_after))

    # AC-BSRU2 - the refusal returns before any measurement, read off source
    # positions rather than promised by a comment.
    guard_at = src_tool.find("if unknown:")
    # R3667: the call now carries the optional round label, so this arm is
    # re-pointed BY NAME at the call site rather than relaxed - the law it
    # pins (a refusal returns before any measurement) is unchanged.
    measure_at = src_tool.find("payload = measure(")
    band = (src_tool[guard_at:measure_at]
            if 0 <= guard_at < measure_at else "ABSENT")
    source_ok = (0 <= guard_at < measure_at and band.count("measure(") == 0
                 and src_tool.count("KNOWN_FLAGS") >= 2
                 and "E_BSR_ARGS" in band)
    ok("AC-BSRU2", source_ok,
       "guard=%d measure=%d band_calls=%d known=%d"
       % (guard_at, measure_at, band.count("measure("),
          src_tool.count("KNOWN_FLAGS")))

    # AC-BSRU3 - the two shipped flags keep their exact meaning, and the
    # bare invocation still reaches the rollout.
    # R3714: this arm used to stub ONLY do_check/do_control/measure, so the
    # bare call reached main()'s pre-apply steps for real and rewrote
    # docs/status-export.json and preview/index.html against the repo root -
    # measured by running the suite and watching both mtimes move. A suite
    # documented read-only must not touch the tracked face, so the three
    # rollout writers are stubbed here too and counted separately: the arm
    # still proves the dispatch, and now proves it without writing.
    mark = {"check": 0, "control": 0, "measure": 0}
    side = {"face": 0, "entry": 0, "matrix": 0}
    real_check, real_control = bsr.do_check, bsr.do_control
    real_side = (bsr.refresh_export_face, bsr.refresh_entry_pages,
                 bsr.refresh_matrix_doc)

    def fake_check():
        mark["check"] += 1
        return 0

    def fake_control():
        mark["control"] += 1
        return 0

    def fake_measure(*_a, **_k):
        mark["measure"] += 1
        raise RuntimeError("MEASURE-CALLED")

    def fake_face():
        side["face"] += 1
        return (True, "", {"stamp": "S", "latest": "L", "bytes": 1})

    def fake_entry():
        side["entry"] += 1
        return (True, "", {})

    def fake_matrix():
        side["matrix"] += 1
        return (True, "", {})

    def run_marked(argv):
        for key in mark:
            mark[key] = 0
        for key in side:
            side[key] = 0
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = bsr.main(argv)
        except RuntimeError:
            rc = "MEASURED"
        return rc, dict(mark)

    try:
        bsr.do_check, bsr.do_control, bsr.measure = (fake_check, fake_control,
                                                     fake_measure)
        (bsr.refresh_export_face, bsr.refresh_entry_pages,
         bsr.refresh_matrix_doc) = (fake_face, fake_entry, fake_matrix)
        r_check = run_marked(["x", "--check"])
        r_control = run_marked(["x", "--control"])
        r_both = run_marked(["x", "--check", "--control"])
        r_bare = run_marked(["x"])
        side_bare = dict(side)
    finally:
        bsr.do_check, bsr.do_control, bsr.measure = (real_check, real_control,
                                                     real_measure)
        (bsr.refresh_export_face, bsr.refresh_entry_pages,
         bsr.refresh_matrix_doc) = real_side
    keep_ok = (r_check == (0, {"check": 1, "control": 0, "measure": 0})
               and r_control == (0, {"check": 0, "control": 1, "measure": 0})
               and r_both == (0, {"check": 1, "control": 0, "measure": 0})
               and r_bare == ("MEASURED",
                              {"check": 0, "control": 0, "measure": 1}))
    ok("AC-BSRU3", keep_ok,
       "check=%s control=%s both=%s bare=%s writers=%s"
       % (r_check, r_control, r_both, r_bare, side_bare))

    # AC-BSRW1..AC-BSRW3 (R3651): the face is applied BEFORE the families and
    # once more after the pair lands. Both faces are recorded, so the order is
    # read off events rather than promised by a comment.
    order_world = tempfile.mkdtemp(prefix="bsr_order_")
    order_preview = os.path.join(order_world, "preview")
    os.makedirs(order_preview)
    for name in ("index.html", "lobby-session-trace.html",
                 "ledger-reconcile-face.html"):
        with open(os.path.join(order_preview, name), "wb") as fh:
            fh.write(b"x\n")
    keep_order = (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
                  bsr.OUT_HTML, bsr.refresh_export_face,
                  bsr.refresh_entry_pages, bsr.refresh_matrix_doc)
    bsr.PREVIEW = order_preview
    bsr.OUT_JSON = os.path.join(order_preview, "battery-shard-report.json")
    bsr.OUT_HTML = os.path.join(order_preview, "battery-shard-report.html")
    bsr.FAMILIES = (("pa-", "fam-a", "a"), ("pb-", "fam-b", "b"))
    events = []

    def rec_family(prefix):
        events.append(("family", prefix,
                       os.path.exists(bsr.OUT_JSON)
                       or os.path.exists(bsr.OUT_HTML)))
        return (0, stream(700, 5000, GREEN_ROWS, (0, 2, 2, 1.0)))

    def rec_face():
        events.append(("face", "-",
                       os.path.exists(bsr.OUT_JSON)
                       and os.path.exists(bsr.OUT_HTML)))
        return (True, "", {"stamp": "S", "latest": "L", "bytes": 1,
                           "gate": "CURRENT"})

    def rec_entry():
        events.append(("entry", "-",
                       os.path.exists(bsr.OUT_JSON)
                       and os.path.exists(bsr.OUT_HTML)))
        return (True, "", {})

    bsr.run_family = rec_family
    bsr.refresh_export_face = rec_face
    bsr.refresh_entry_pages = rec_entry
    # The matrix step is graded by AC-BSM1 below, so this world stubs it out
    # without recording and keeps the five events AC-BSRW1/AC-BSRW3 pinned.
    bsr.refresh_matrix_doc = lambda: (True, "", {})
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_order = bsr.main(["battery_shard_report.py"])
        kinds = [e[0] for e in events]
    finally:
        (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
         bsr.OUT_HTML, bsr.refresh_export_face,
         bsr.refresh_entry_pages, bsr.refresh_matrix_doc) = keep_order
    # AC-BSRW1 pins the face/family relation; the entry kind is graded by
    # AC-BSEO1 below, so this arm reads the two kinds it pinned and neither
    # relaxes its own order nor borrows the new one.
    kinds_pinned = [k for k in kinds if k in ("face", "family")]
    order_ok = (kinds_pinned == ["face", "family", "family", "face"]
                and rc_order == 0)
    no_early_family = bool(kinds_pinned) and kinds_pinned[0] == "face"
    ok("AC-BSRW1", order_ok and no_early_family,
       "order=%s rc=%d first=%s"
       % ("->".join(kinds), rc_order,
          kinds_pinned[0] if kinds_pinned else "NONE"))

    # AC-BSRW3 - the second face call sees BOTH halves on disk while the first
    # one saw neither, so the post-apply kept its R3524 meaning.
    halves_ok = (len(events) == 5 and events[0][2] is False
                 and events[4][2] is True)
    ordered_landed = (
        os.path.exists(os.path.join(order_preview,
                                    "battery-shard-report.json"))
        and os.path.exists(os.path.join(order_preview,
                                        "battery-shard-report.html")))
    ok("AC-BSRW3", halves_ok and ordered_landed,
       "pre_halves=%s post_halves=%s landed=%s"
       % (events[0][2] if events else "NONE",
          events[4][2] if len(events) == 5 else "NONE", ordered_landed))

    # AC-BSRW2 - a refused pre-apply is named, spends ZERO families and leaves
    # zero page bytes: the refusal is bought before the 500s, not after it.
    refusal_world = tempfile.mkdtemp(prefix="bsr_pre_")
    refusal_preview = os.path.join(refusal_world, "preview")
    os.makedirs(refusal_preview)
    keep_ref = (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
                bsr.OUT_HTML, bsr.refresh_export_face,
                bsr.refresh_entry_pages)
    bsr.PREVIEW = refusal_preview
    bsr.OUT_JSON = os.path.join(refusal_preview, "battery-shard-report.json")
    bsr.OUT_HTML = os.path.join(refusal_preview, "battery-shard-report.html")
    bsr.FAMILIES = (("pa-", "fam-a", "a"),)
    spent = []
    bsr.run_family = lambda prefix: spent.append(prefix)
    bsr.refresh_export_face = lambda: (
        False, "E_BSR_FACE_UNPROVEN ok=False queue=STALE", {})
    bsr.refresh_entry_pages = lambda: (True, "", {})
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_pre = bsr.main(["battery_shard_report.py"])
        pre_out = buf.getvalue()
        pre_files = sorted(os.listdir(refusal_preview))
    finally:
        (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
         bsr.OUT_HTML, bsr.refresh_export_face,
         bsr.refresh_entry_pages) = keep_ref
    ok("AC-BSRW2",
       rc_pre == 2 and not spent and pre_files == []
       and "E_BSR_FACE_PRE_REFUSED" in pre_out,
       "rc=%d families=%d files=%d named=%s"
       % (rc_pre, len(spent), len(pre_files),
          "E_BSR_FACE_PRE_REFUSED" in pre_out))
    shutil.rmtree(order_world, ignore_errors=True)
    shutil.rmtree(refusal_world, ignore_errors=True)

    # AC-BSEO1..AC-BSEO4 (R3662): the export-derived entry pages are
    # re-rendered BETWEEN the export pre-apply and the first family, in the
    # shipped order, and a refusing writer is named before a family is spent.
    entry_world = tempfile.mkdtemp(prefix="bsr_entry_")
    entry_preview = os.path.join(entry_world, "preview")
    os.makedirs(entry_preview)
    keep_entry = (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
                  bsr.OUT_HTML, bsr.refresh_export_face,
                  bsr.refresh_entry_pages, bsr.refresh_matrix_doc)
    bsr.PREVIEW = entry_preview
    bsr.OUT_JSON = os.path.join(entry_preview, "battery-shard-report.json")
    bsr.OUT_HTML = os.path.join(entry_preview, "battery-shard-report.html")
    bsr.FAMILIES = (("pa-", "fam-a", "a"),)
    seq = []
    bsr.run_family = lambda prefix: (
        seq.append("family")
        or (0, stream(700, 5000, GREEN_ROWS, (0, 2, 2, 1.0))))
    bsr.refresh_export_face = lambda: (
        seq.append("face")
        or (True, "", {"stamp": "S", "latest": "L", "bytes": 1,
                       "gate": "CURRENT"}))
    bsr.refresh_entry_pages = lambda: (seq.append("entry") or (True, "", {}))
    bsr.refresh_matrix_doc = lambda: (True, "", {})
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_entry = bsr.main(["battery_shard_report.py"])
        entry_out = buf.getvalue()
    finally:
        (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
         bsr.OUT_HTML, bsr.refresh_export_face,
         bsr.refresh_entry_pages, bsr.refresh_matrix_doc) = keep_entry
    # R3668: the matrix step now sits in this same ring and is graded by
    # AC-BSM1, so this arm reads only the three kinds it pinned.
    seq_pinned = [k for k in seq if k in ("face", "entry", "family")]
    ok("AC-BSEO1",
       seq_pinned == ["face", "entry", "family", "face"] and rc_entry == 0
       and "BSR entry pages pre=RENDERED" in entry_out,
       "seq=%s rc=%d announced=%s"
       % ("->".join(seq), rc_entry,
          "BSR entry pages pre=RENDERED" in entry_out))

    # AC-BSEO2 - the shipped order and the shipped flags, read off a fake
    # runner's argv; a --check here would be a second judge and is refused.
    # R3676: the ORDER is now a law with a reason, not a snapshot of one. The
    # index quotes the chain pair's check row, so a pass that rendered the index
    # first could quote a row the same pass had not yet refreshed - measured as
    # E_CLG_ENTRY_PAGES entry-index=rc2 at the R3676 closeout gate while the
    # chain itself read rc=0. The chain is therefore pinned to come first.
    calls = []

    def entry_recorder(script, argv):
        calls.append((os.path.basename(script), list(argv)))
        return (0, "")

    ok2, note2, _ = bsr.refresh_entry_pages(runner=entry_recorder)
    want_calls = [("first_yuan_chain.py", []),
                  ("deliverable_index.py", ["--write"])]
    ok("AC-BSEO2", ok2 and calls == want_calls,
       "calls=%s note=%s" % (calls, note2 or "-"))

    # AC-BSEO3 - a refusal is named, spends ZERO families and leaves zero page
    # bytes: the bargain the pre-apply strikes is the bargain this keeps.
    refuse_world = tempfile.mkdtemp(prefix="bsr_entry_ref_")
    refuse_preview = os.path.join(refuse_world, "preview")
    os.makedirs(refuse_preview)
    keep_r2 = (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
               bsr.OUT_HTML, bsr.refresh_export_face,
               bsr.refresh_entry_pages)
    bsr.PREVIEW = refuse_preview
    bsr.OUT_JSON = os.path.join(refuse_preview, "battery-shard-report.json")
    bsr.OUT_HTML = os.path.join(refuse_preview, "battery-shard-report.html")
    bsr.FAMILIES = (("pa-", "fam-a", "a"),)
    spent2 = []
    bsr.run_family = lambda prefix: spent2.append(prefix)
    bsr.refresh_export_face = lambda: (
        True, "", {"stamp": "S", "latest": "L", "bytes": 1, "gate": "CURRENT"})
    bsr.refresh_entry_pages = lambda: (
        False, "E_BSR_ENTRY_REFUSED entry-index rc=2: boom", {})
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_r2 = bsr.main(["battery_shard_report.py"])
        r2_out = buf.getvalue()
        r2_files = sorted(os.listdir(refuse_preview))
    finally:
        (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
         bsr.OUT_HTML, bsr.refresh_export_face,
         bsr.refresh_entry_pages) = keep_r2
    ok("AC-BSEO3",
       rc_r2 == 2 and not spent2 and r2_files == []
       and "E_BSR_ENTRY_PRE_REFUSED" in r2_out,
       "rc=%d families=%d files=%d named=%s"
       % (rc_r2, len(spent2), len(r2_files),
          "E_BSR_ENTRY_PRE_REFUSED" in r2_out))

    # AC-BSEO4 - the two pages refreshed here are the two the closeout gate
    # actually grades, so a third entry page appearing upstream reddens HERE
    # instead of landing a pass that never refreshed it.
    gate_src = read_text(os.path.join(ROOT, "tools", "closeout_gate.py"))
    gate_scripts = re.findall(
        r'ENTRY_PAGES\s*=\s*\(\((.*?)\)\)', gate_src, re.S)
    named = re.findall(r'"([a-z_]+\.py)"', gate_scripts[0]) if gate_scripts else []
    ours = [s for _n, s, _a in bsr.ENTRY_WRITERS]
    no_check = all("--check" not in a for _n, _s, a in bsr.ENTRY_WRITERS)
    ok("AC-BSEO4", bool(named) and named == ours and no_check,
       "gate=%s ours=%s no_check=%s" % (named, ours, no_check))
    shutil.rmtree(entry_world, ignore_errors=True)
    shutil.rmtree(refuse_world, ignore_errors=True)

    # AC-BSM1..AC-BSM3 (R3668): the matrix document quotes the registry, so a
    # tree that moved a suite makes it stale before the family that asks it can
    # be graded - and the shipped writer is the place that must remember, not
    # the operator.
    matrix_world = tempfile.mkdtemp(prefix="bsr_matrix_")
    matrix_preview = os.path.join(matrix_world, "preview")
    os.makedirs(matrix_preview)
    keep_mx = (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
               bsr.OUT_HTML, bsr.refresh_export_face,
               bsr.refresh_entry_pages, bsr.refresh_matrix_doc)
    bsr.PREVIEW = matrix_preview
    bsr.OUT_JSON = os.path.join(matrix_preview, "battery-shard-report.json")
    bsr.OUT_HTML = os.path.join(matrix_preview, "battery-shard-report.html")
    bsr.FAMILIES = (("pa-", "fam-a", "a"),)
    mx_seq = []
    bsr.run_family = lambda prefix: (
        mx_seq.append("family")
        or (0, stream(700, 5000, GREEN_ROWS, (0, 2, 2, 1.0))))
    bsr.refresh_export_face = lambda: (
        mx_seq.append("face")
        or (True, "", {"stamp": "S", "latest": "L", "bytes": 1,
                       "gate": "CURRENT"}))
    bsr.refresh_entry_pages = lambda: (mx_seq.append("entry") or (True, "", {}))
    bsr.refresh_matrix_doc = lambda: (mx_seq.append("matrix") or (True, "", {}))
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_mx = bsr.main(["battery_shard_report.py"])
        mx_out = buf.getvalue()
    finally:
        (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
         bsr.OUT_HTML, bsr.refresh_export_face,
         bsr.refresh_entry_pages, bsr.refresh_matrix_doc) = keep_mx
    ok("AC-BSM1",
       mx_seq == ["face", "entry", "matrix", "family", "face"] and rc_mx == 0
       and "BSR matrix pre=WRITTEN" in mx_out,
       "seq=%s rc=%d announced=%s"
       % ("->".join(mx_seq), rc_mx, "BSR matrix pre=WRITTEN" in mx_out))

    # AC-BSM2 - the shipped call, read off a fake runner's argv: one --write,
    # never a --check (the reconciler's own check stays the only verdict).
    mx_calls = []

    def matrix_recorder(script, argv):
        mx_calls.append((os.path.basename(script), list(argv)))
        return (0, "")

    ok2m, note2m, _ = bsr.refresh_matrix_doc(runner=matrix_recorder)
    want_matrix = [("suite_matrix_reconcile.py", ["--write"])]
    ok("AC-BSM2", ok2m and mx_calls == want_matrix,
       "calls=%s note=%s" % (mx_calls, note2m or "-"))

    # AC-BSM3 - a refusal is named, spends ZERO families and lands zero page
    # bytes, the same bargain the face and entry steps strike.
    mx_ref_world = tempfile.mkdtemp(prefix="bsr_matrix_ref_")
    mx_ref_preview = os.path.join(mx_ref_world, "preview")
    os.makedirs(mx_ref_preview)
    keep_mxr = (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
                bsr.OUT_HTML, bsr.refresh_export_face,
                bsr.refresh_entry_pages, bsr.refresh_matrix_doc)
    bsr.PREVIEW = mx_ref_preview
    bsr.OUT_JSON = os.path.join(mx_ref_preview, "battery-shard-report.json")
    bsr.OUT_HTML = os.path.join(mx_ref_preview, "battery-shard-report.html")
    bsr.FAMILIES = (("pa-", "fam-a", "a"),)
    spent_mx = []
    bsr.run_family = lambda prefix: spent_mx.append(prefix)
    bsr.refresh_export_face = lambda: (
        True, "", {"stamp": "S", "latest": "L", "bytes": 1, "gate": "CURRENT"})
    bsr.refresh_entry_pages = lambda: (True, "", {})
    bsr.refresh_matrix_doc = lambda: (
        False, "E_BSR_MATRIX_REFUSED rc=2: E_EDM_BAD_FLAGS", {})
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_mxr = bsr.main(["battery_shard_report.py"])
        mxr_out = buf.getvalue()
        mxr_files = sorted(os.listdir(mx_ref_preview))
    finally:
        (bsr.FAMILIES, bsr.run_family, bsr.PREVIEW, bsr.OUT_JSON,
         bsr.OUT_HTML, bsr.refresh_export_face,
         bsr.refresh_entry_pages, bsr.refresh_matrix_doc) = keep_mxr
    ok("AC-BSM3",
       rc_mxr == 2 and not spent_mx and mxr_files == []
       and "E_BSR_MATRIX_PRE_REFUSED" in mxr_out,
       "rc=%d families=%d files=%d named=%s"
       % (rc_mxr, len(spent_mx), len(mxr_files),
          "E_BSR_MATRIX_PRE_REFUSED" in mxr_out))
    shutil.rmtree(matrix_world, ignore_errors=True)
    shutil.rmtree(mx_ref_world, ignore_errors=True)

    # ---- AC-RL1..AC-RL4 (R3667 pin): the page's round is a DERIVED field, and
    # a pass whose window died before its append named a round it never
    # measured in (landed pair read R3665 under a tick of 3666). AC-RL1 - the
    # explicit round wins and the tick-derived path is byte-for-byte unmoved.
    keep_rl = (bsr.FAMILIES, bsr.run_family, bsr.live_round)
    bsr.FAMILIES = (("pa-", "fam-a", "a"),)
    bsr.run_family = lambda prefix: (
        0, stream(700, 5000, GREEN_ROWS, (0, 2, 2, 1.0)))
    bsr.live_round = lambda: "R9999"
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            p_pin = bsr.measure("R3667")
            p_tick = bsr.measure()
    finally:
        bsr.FAMILIES, bsr.run_family, bsr.live_round = keep_rl

    def no_label(payload):
        q = copy.deepcopy(payload)
        q.pop("round", None)
        q.pop("generated_at", None)
        return q

    ok("AC-RL1",
       p_pin["round"] == "R3667" and p_tick["round"] == "R9999"
       and no_label(p_pin) == no_label(p_tick),
       "pin=%s tick=%s rest_equal=%s"
       % (p_pin["round"], p_tick["round"],
          no_label(p_pin) == no_label(p_tick)))

    # AC-RL2/AC-RL3 - a relabel is judged by the same gate that grades a fresh
    # landing, and only the label moves. R3667: the fixture is a world the
    # WRITER could write - built by the shipped measure() against a stub
    # registry - because copying the LIVE pair made these arms redden their own
    # page mid-pass: a widening pass grows the page's own row in the live
    # registry before the pass that measures it can rewrite the pair, so the
    # copy is registry-stale by construction and the gate rightly refuses it.
    rl_world = tempfile.mkdtemp(prefix="bsr_relabel_")
    rl_preview = os.path.join(rl_world, "preview")
    os.makedirs(rl_preview)
    for link in bsr.LINKS:
        with io.open(os.path.join(rl_preview, link), "w",
                     encoding="utf-8") as fh:
            fh.write("x")
    rl_json = os.path.join(rl_preview, "battery-shard-report.json")
    rl_html = os.path.join(rl_preview, "battery-shard-report.html")
    keep_rl2 = (bsr.FAMILIES, bsr.run_family, bsr.live_round,
                bsr.expected_from_registry, bsr.PREVIEW, bsr.OUT_JSON,
                bsr.OUT_HTML)
    bsr.FAMILIES = (("pa-", "fam-a", "a"),)
    bsr.run_family = lambda prefix: (
        0, stream(700, 5000, GREEN_ROWS, (0, 2, 2, 1.0)))
    bsr.live_round = lambda: "R9999"
    bsr.expected_from_registry = lambda: (700, 5000, {"fam-a": (2, 5)})
    bsr.PREVIEW = rl_preview
    bsr.OUT_JSON = rl_json
    bsr.OUT_HTML = rl_html
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            landed = bsr.measure("R3667")
        with io.open(rl_json, "w", encoding="utf-8", newline="") as fh:
            fh.write(bsr.dumps(landed))
        with io.open(rl_html, "w", encoding="utf-8", newline="") as fh:
            fh.write(bsr.render_html(landed))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_rl = bsr.do_relabel("R7777")
            chk_rl = bsr.do_check()
        relabel_out = buf.getvalue()
        after_l = json.loads(read_text(rl_json))
        after_html_l = read_text(rl_html)
        bad = copy.deepcopy(after_l)
        bad["totals"]["selected"] = bad["totals"]["selected"] + 1
        with io.open(rl_json, "w", encoding="utf-8", newline="") as fh:
            fh.write(bsr.dumps(bad))
        with io.open(rl_html, "w", encoding="utf-8", newline="") as fh:
            fh.write(bsr.render_html(bad))
        red_before = (stat_sig(rl_json), stat_sig(rl_html))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_ref = bsr.do_relabel("R7778")
        ref_out = buf.getvalue()
        red_after = (stat_sig(rl_json), stat_sig(rl_html))
    finally:
        (bsr.FAMILIES, bsr.run_family, bsr.live_round,
         bsr.expected_from_registry, bsr.PREVIEW, bsr.OUT_JSON,
         bsr.OUT_HTML) = keep_rl2
    shutil.rmtree(rl_world, ignore_errors=True)

    ok("AC-RL2",
       rc_rl == 0 and after_l["round"] == "R7777"
       and after_html_l == bsr.render_html(after_l) and chk_rl == 0
       and rc_ref == 2 and "E_BSR_RELABEL_CHECK" in ref_out
       and red_before == red_after,
       "relabel_rc=%d round=%s fixed=%s check_rc=%d refuse_rc=%d "
       "refuse_named=%s untouched=%s"
       % (rc_rl, after_l["round"],
          after_html_l == bsr.render_html(after_l), chk_rl, rc_ref,
          "E_BSR_RELABEL_CHECK" in ref_out, red_before == red_after))

    moved = [k for k in ("families", "totals", "generated_at", "registry",
                         "verdict")
             if bsr.dumps(after_l[k]) != bsr.dumps(landed[k])]
    ok("AC-RL3", not moved and landed["round"] != after_l["round"],
       "moved=%s from=%s to=%s" % (moved or "-", landed["round"],
                                   after_l["round"]))

    # AC-RL4 - the snapshot age is printed by the live gate and it says the
    # truth: the page's own round and the live tick, read off a real --check.
    # R3667: rc is NOT pinned to 0 here - a page whose pair is registry-stale
    # (any window between a widening and its rewrite) is a legitimate snapshot
    # and its verdict belongs to --check and the page family, not to this
    # diagnostic arm; what this arm pins is the line's truth.
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_chk = bsr.do_check()
    chk_out = buf.getvalue()
    m_lag = re.search(r"BSR-CHECK round=(\S+) tick=(\S+) snapshot_lag=(\S+)",
                      chk_out)
    live_pair = json.loads(read_text(PAIR_JSON))
    want_lag = "yes" if live_pair.get("round") != bsr.live_round() else "no"
    ok("AC-RL4",
       rc_chk in (0, 2) and bool(m_lag)
       and m_lag.group(1) == live_pair.get("round")
       and m_lag.group(2) == bsr.live_round()
       and m_lag.group(3) == want_lag
       and re.match(r"^R\d+$", live_pair.get("round") or "") is not None,
       "rc=%d line=%s" % (rc_chk, m_lag.group(0) if m_lag else "ABSENT"))

    # AC-BSRU4 - zero regression, and the registry declares the arm count the
    # suite really runs (14 before this pin, 18 after it, 21 with R3651, 25
    # with R3662, 29 with R3667, 32 with R3668).
    prior_green = (len(CHECKS) == 31 and not FAILS)
    row = re.search(
        r'"os-battery-shard-report",\s*'
        r'os\.path\.join\("\.\.", "os", "test_battery_shard_report\.py"\),'
        r'\s*(\d+)\)', read_text(REGISTRY))
    declared = int(row.group(1)) if row else -1
    ok("AC-BSRU4", prior_green and declared == 32,
       "prior_green=%s prior_arms=%d declared=%d want=32"
       % (prior_green, len(CHECKS), declared))

    total = len(CHECKS)
    passed = total - len(FAILS)
    if FAILS:
        print("SUITE FAIL %d/%d" % (passed, total))
        return 1
    print("SUITE PASS %d/%d" % (passed, total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
