"""battery_shard_report - a CEO-visible face for supervised shards (R2799).

The full reconcile battery covers every registered suite and needs thousands
of seconds in a single leg, so in practice it is permanently "owed".  R2797
shipped tools/battery_shard.py, which can green or redden ONE family of suites
in seconds - but that runner only prints stdout, so nothing on disk told a
reader whether the families touched this week were green.

This module runs the requested families through the SHIPPED shard runner,
parses its real closing and per-suite rows, and lands
preview/battery-shard-report.{json,html}.  Every number on the page is parsed
from that stdout or re-derived from the registry; none of them is typed here.

  python tools/battery_shard_report.py            # measure + render
  python tools/battery_shard_report.py --check    # read-only verification
  python tools/battery_shard_report.py --control  # the gate must redden

Exit codes: 0 pass, 2 refuse or red.

R3082: the page now carries the OTHER half of the criteria denominator. R3081
made the runner print crit_unchecked and taught this reader to parse it, but
the published pair was still the R2800 render, so --check read
E_REGISTRY_DRIFT on every family: the registry has grown since that render and
the page cannot be trusted to say by how much. The pair is regenerated here,
and the count is printed where a reader already looks: totals line plus one
column per family. A leg that predates the field (crit_unchecked_seen=0) prints
the word in Chinese rather than a measured 0, and unchecked_cell() is the
single source both the page and check_payload use.
"""

import ast
import copy
import io
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PREVIEW = os.path.join(ROOT, "preview")
OUT_JSON = os.path.join(PREVIEW, "battery-shard-report.json")
OUT_HTML = os.path.join(PREVIEW, "battery-shard-report.html")
SHARD = os.path.join(HERE, "battery_shard.py")
STATE = os.path.join(ROOT, "src", "os", "state.json")
EXPORT_SRC = os.path.join(ROOT, "src", "os")


def refresh_export_face():
    """AC-BSRB13 (R3524): landing this board page and re-deriving the CEO face
    are ONE write.

    Measured at R3523: this producer's pair is a meta board page, so it can
    never become `latest_artifact` - it only lands in the skipped audit. While
    the producer ran detached, nothing re-derived that audit afterwards, so the
    export face aged in place and three suites reddened on the next window that
    looked. The law is the birth site: the shipped writer runs in THIS process,
    after both halves are on disk, so the landing and the re-derivation cannot
    be separated again by scheduling.

    Returns (ok, note, proof). A refusing writer is reported by name instead of
    raised: the pair is already landed, and the exit code is what a driver
    reads.
    """
    if EXPORT_SRC not in sys.path:
        sys.path.insert(0, EXPORT_SRC)
    import export_round as ER
    import board_face_landing as BFL
    stamp = ER.datetime.datetime.now(ER.TZ).replace(microsecond=0).isoformat()
    try:
        ok, derived, proof = ER.write(ROOT, stamp, corpus=BFL.tree_corpus(ROOT))
    except Exception as exc:
        return (False, "E_BSR_FACE_REFUSED %s: %s"
                % (type(exc).__name__, exc), {})
    gate = (proof or {}).get("gate")
    if not ok or gate != "CURRENT":
        return (False, "E_BSR_FACE_UNPROVEN ok=%s queue=%s" % (ok, gate),
                proof or {})
    return True, "", {"stamp": stamp,
                      "bytes": (proof or {}).get("bytes"),
                      "latest": (derived or {}).get("latest")}


# The two export-derived entry pages, in the shipped converging order and with
# the shipped flags.  deliverable_index first (it re-applies the export face
# itself), then the chain bare render, then each writer's own --check is still
# the only judge - this module parses nothing about them.
ENTRY_WRITERS = (("entry-first-yuan-chain", "first_yuan_chain.py", []),
                 ("entry-index", "deliverable_index.py", ["--write"]))


def run_entry_writer(script, argv):
    cmd = [sys.executable, script] + list(argv)
    proc = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT)
    return (proc.returncode,
            proc.stdout.decode("utf-8", "replace").replace("\r\n", "\n"))


def refresh_entry_pages(runner=None):
    """AC-BSEO1..AC-BSEO3 (R3662): the entry pages are re-rendered BETWEEN the
    export pre-apply and the first family.

    Measured at R3661: `refresh_export_face()` runs before `measure()` (R3651)
    so the families grade a fresh export face - but the two pages DERIVED from
    that face (`deliverable_index`, `first_yuan_chain`) were left at the
    previous round's render, and the closeout family asks them through
    `closeout_gate.check_entry_pages()`.  A pass that changed anything the
    entry pages quote therefore landed RED on that family and needed a second
    pass: the first pass of R3661 read 4/8 and with the ring converged the
    same family read 8/8.

    The repair is one call site, not a second law: the two shipped writers run
    in their shipped order, and a refusal is named and cheap (it spends zero
    families, which is the point of running it before them).
    """
    run = runner or run_entry_writer
    for name, script, argv in ENTRY_WRITERS:
        rc, out = run(os.path.join(HERE, script), argv)
        if rc != 0:
            tail = [l for l in (out or "").splitlines() if l.strip()][-1:]
            return (False, "E_BSR_ENTRY_REFUSED %s rc=%s: %s"
                    % (name, rc, (tail[0] if tail else "")[:300]), {})
    return True, "", {}


# The matrix document quotes the registry, so a tree that adds or removes a
# suite makes it stale before this pass can grade the family that asks
# (AC-BFU7).  R3667 paid that by hand after four new arms.  The call site
# belongs in this ring for the same reason the entry pages do: a landing must
# not depend on the operator remembering a second command.
MATRIX_WRITER = os.path.join(ROOT, "src", "os", "suite_matrix_reconcile.py")


def refresh_matrix_doc(runner=None):
    """AC-BSM1..AC-BSM3 (R3668): the matrix document is regenerated BEFORE the
    first family.

    Measured at R3667: four new suite arms moved the registry and
    `suite_matrix_reconcile.py --check` read STALE-CONTENT on every row, which
    reddened `os-battery-followup` AC-BFU7 at family time until the reconciler
    was run by hand.  One call site, one judge: the reconciler's own `--check`
    stays the only verdict on the document and this module parses nothing
    about it.
    """
    run = runner or run_entry_writer
    rc, out = run(MATRIX_WRITER, ["--write"])
    if rc != 0:
        tail = [l for l in (out or "").splitlines() if l.strip()][-1:]
        return (False, "E_BSR_MATRIX_REFUSED rc=%s: %s"
                % (rc, (tail[0] if tail else "")[:300]), {})
    return True, "", {}


def live_round():
    """The round this page is rendered in, read from the state tick (R3355).

    The page printed the literal R3082 for 250+ rounds while being regenerated
    daily - a CEO-visible face naming a round that no longer existed. The tick
    is the only number that moves with the tree; a missing or unreadable state
    file reads R? instead of inventing one.
    """
    try:
        with io.open(STATE, encoding="utf-8") as handle:
            return "R%d" % int(json.load(handle)["tick"])
    except (OSError, ValueError, KeyError, TypeError):
        return "R?"

# label prefix, family key, what the family guards.  These are the REQUEST;
# every number that comes back is measured.
FAMILIES = (
    ("lobby", "\u5927\u5385\u5b9e\u65f6\u5c42", "\u4f1a\u8bdd\u3001\u623f\u95f4\u3001\u9650\u6d41\u3001UGC \u95f8\u3001\u6301\u4e45\u5316"),
    ("os-export", "OS \u5bfc\u51fa\u9762", "\u5bfc\u51fa\u65b0\u9c9c\u5ea6\u3001\u53d1\u5e03\u8def\u5f84\u3001\u4e00\u81f4\u6027"),
    ("os-queue", "OS \u961f\u5217\u9762", "\u961f\u5934/\u961f\u5c3e/\u5360\u4f4d/\u76d6\u7ae0/\u4ea4\u4ed8"),
    ("os-ledger", "OS \u53f0\u8d26\u9762", "\u53cc\u5f0f\u8bb0\u8d26\u3001\u5bf9\u8d26\u95f8\u3001\u53f0\u8d26\u5f52\u6863\u3001\u5224\u636e\u524d\u7f00"),
    ("os-battery", "OS \u7535\u6c60\u9762", "\u5206\u7247\u5668\u3001\u5168\u91cf\u7535\u6c60\u53e3\u5f84\u3001\u81ea\u6d4b\u8bd5"),
    ("os-deliverable", "OS \u4ea4\u4ed8\u9762", "\u5165\u53e3\u9875\u751f\u6210\u5668\u3001\u94fe\u63a5\u8986\u76d6"),
    # R3652: the payment line is the one every buyer is gated on, and the last
    # full leg measured its 21 suites at 45.1s - the cheapest real widening on
    # the registry. Prefix "pay" overlaps no other family prefix.
    ("pay", "\u652f\u4ed8\u9762", "\u652f\u4ed8\u7ba1\u9053\u3001\u56de\u8c03\u9a8c\u7b7e\u3001\u91cd\u6295\u5e42\u7b49\u3001\u8ba2\u5355\u5f00\u5173"),
    # R3653: the member line guards expiry, the banner queue and every persisted
    # face, and its 22 suites were measured green in 9.8s (173 criteria), the
    # cheapest full-green widening the registry offers. Prefix "member" overlaps
    # no other family prefix.
    ("member", "\u4f1a\u5458\u9762", "\u4f1a\u5458\u5230\u671f\u3001\u6a2a\u5e45\u961f\u5217\u3001\u6301\u4e45\u5316\u9762"),
    # R3654: the UGC line is the posting surface every creator touches, and its
    # 30 suites were measured green in 37.3s (251 criteria) - the cheapest
    # remaining full-green widening, while ledger (304 suites, 1140.5s) and
    # funnel (19 suites, 184.3s) do not fit one window. Prefix "ugc" overlaps
    # no other family prefix.
    ("ugc", "UGC \u9762", "msgSecCheck \u7ebf\u8def\u4e0e\u9762\u3001\u5ba1\u6838\u5e2d\u3001\u6c34\u4f4d\u65e5\u5fd7\u3001\u6c60/\u6392\u7a7a/\u6279\u6b21\u6301\u4e45\u5316"),
    # R3655: the funnel line guards the first-yuan chain (SKU buckets, routing,
    # conservation, the water journal) and its 19 suites were measured green in
    # 17.7s (151 criteria) after one test-hygiene repair. The 184.3s the
    # 2026-11-15 leg estimated was the old leg's cost, not this family's.
    ("funnel", "funnel \u9762", "\u9996\u5143\u94fe\u8def\u3001SKU \u6876\u4e0e\u6392\u5e8f\u3001\u8def\u7531\u3001\u5b88\u6052\u4e0e\u6c34\u4f4d\u65e5\u5fd7"),
    # R3656: ledger is the last big family and does not fit one window (304
    # suites, and 986.3s of that sits under ledger-apimarket alone), so it is
    # split by measured sub-prefix. ledger-apidev guards the API developer line
    # (key lifecycle, rate limits, reject windows, the usage log) and its 23
    # suites were measured green in 5.6s (200 criteria) once the registry source
    # was restored to pure ASCII - two of those suites read it with the ascii
    # codec and had been dying on three stray bytes. Prefix "ledger-apidev"
    # overlaps no other family.
    ("ledger-apidev", "API \u5f00\u53d1\u8005\u9762", "\u5bc6\u94a5\u751f\u547d\u5468\u671f\u3001\u9650\u6d41\u3001\u62d2\u5426\u7a97\u53e3\u3001\u7528\u91cf\u65e5\u5fd7"),
    # R3657: the five cheap ledger sub-prefixes R3656 costed are taken in one
    # pass - each leg was measured green standalone before these rows existed
    # (freetrial 17/125 in 4.8s, honorcert 11/77 in 2.8s, showcase 21/147 in
    # 6.2s, eventtickets 7/55 in 2.0s, curation 8/69 in 2.1s) and together they
    # cost ~18s, which the pass already pays for its heavier families. Each
    # prefix overlaps no other family prefix (AC-LSUB4 reads the table, not an
    # eyeball). The showcase live leg reads 21/147 against the board's 20/140
    # old-leg estimate, so the measured figure is the one recorded.
    ("ledger-freetrial", "\u514d\u8d39\u8bd5\u7528\u9762", "\u8bd5\u7528\u6f0f\u6597\u3001\u4e0a\u9650\u4e0e\u6301\u4e45\u5316"),
    ("ledger-honorcert", "\u8363\u8a89\u8bc1\u4e66\u9762", "\u5e74\u4e66\u5b50\u96c6\u3001\u6388\u4e88\u5bbd\u5ea6\u3001\u96f6\u8fb9\u754c"),
    ("ledger-showcase", "\u5c55\u793a\u7edf\u8ba1\u9762", "\u6708\u5ea6\u7edf\u8ba1\u3001\u91cd\u653e\u3001\u8de8\u6708\u8fb9\u754c"),
    ("ledger-eventtickets", "\u6d3b\u52a8\u7968\u5238\u9762", "\u7968\u5238\u677f\u3001\u4e0a\u9650\u3001\u4f1a\u8bdd\u4e0e\u677f\u6301\u4e45\u5316"),
    ("ledger-curation", "\u7b56\u5c55\u9762", "\u7b56\u5c55\u5408\u5e76\u3001\u6ce8\u518c\u6301\u4e45\u5316\u3001\u6708\u5ea6\u8fb9\u754c"),
    # R3658: six cheap families measured green in one window - watermark 8/50
    # in 74.8s, frontdoor 7/45 in 94.0s, civic 5/34 in 1.1s, panel 3/46 in
    # 44.4s, liveroom 3/25 in 0.7s and minors 3/96 in 10.9s, i.e. 29 suites /
    # 296 criteria together, and no prefix collides with the 16 already shipped.
    ("watermark", "\u6c34\u4f4d\u9762", "\u6c34\u4f4d\u5199\u5165\u3001\u9c81\u68d2\u626b\u63cf\u3001\u89c4\u6a21\u6062\u590d\u4e0e\u7ed1\u5b9a\u4f4d/\u53cc\u6bd4\u7279"),
    ("frontdoor", "\u524d\u95e8\u5361\u9762", "\u5fc3\u8df3\u5361\u3001\u9884\u89c8\u9875\u3001\u9762\u9f84\u3001\u8bed\u6599/\u4ea4\u4ed8/\u94fe/\u7533\u9886\u5361"),
    ("civic", "\u516c\u6c11\u9762", "\u884c\u4e3a\u5206\u5e03\u3001\u6708\u7a97\u3001\u6708\u5ea6\u6bd4\u8d5b\u4e0e\u6301\u4e45\u5316"),
    ("panel", "\u9762\u677f\u9762", "\u9762\u677f\u751f\u6210\u3001\u65e5\u5fd7\u547d\u540d\u7a7a\u95f4\u3001\u5927\u5385\u9762\u677f"),
    ("liveroom", "\u76f4\u64ad\u95f4\u9762", "\u76f4\u64ad\u95f4\u3001\u6301\u4e45\u5316\u3001\u672a\u6210\u5e74\u4eba\u62a4\u680f\u6301\u4e45\u5316"),
    ("minors", "\u672a\u6210\u5e74\u4eba\u9762", "\u672a\u6210\u5e74\u4eba\u9762\u63a5\u7ebf\u3001\u62a4\u680f\u4e0e\u6301\u4e45\u5316"),
    # R3659: ten cheap prefixes costed and graded green in one window before any
    # row existed - os-evidence 16/99 in 13.9s, os-seller 16/96 in 7.6s,
    # os-buyer 10/60 in 5.1s, os-stamp 8/48 in 4.6s, os-followup 8/48 in 45.3s,
    # os-review 8/48 in 7.2s, os-lobby 7/48 in 48.7s, os-residue 9/54 in 11.3s,
    # ledger-proposal 8/61 in 2.0s and ledger-datasub 7/50 in 2.1s, i.e. 97
    # suites / 612 criteria together. Three legs came back red and every red was
    # repaired in window (see the R3659 PIN row); no prefix collides with the 22
    # already shipped.
    ("os-evidence", "\u8bc1\u636e\u9762", "\u8bc1\u636e\u5199\u5165\u5668\u3001\u6355\u83b7\u3001\u5bf9\u7b49\u4e0e\u540d\u5b57\u95f8"),
    ("os-seller", "\u5356\u65b9\u9762", "\u8d28\u91cf\u8bb0\u5206\u5361\u3001\u6708\u4efd\u677f\u4e0e\u8bfb\u9762"),
    ("os-buyer", "\u4e70\u65b9\u9762", "\u8bc4\u5206\u3001\u4eba\u7fa4\u3001\u8d26\u672c\u3001\u9000\u6b3e\u4e0e\u96c6\u4e2d\u5ea6\u677f"),
    ("os-stamp", "\u76d6\u7ae0\u9762", "\u5b9a\u4f4d\u3001\u6b8b\u7559\u3001\u8c41\u514d\u95f8\u4e0e\u6587\u672c\u8986\u76d6"),
    ("os-followup", "\u8ddf\u8fdb\u9762", "\u91cd\u8bd5\u817f\u3001\u5386\u53f2\u3001\u8bc1\u636e\u8303\u56f4\u4e0e\u7f3a\u56e0"),
    ("os-review", "\u590d\u6838\u7a97\u9762", "\u7a97\u53e3\u3001\u5386\u53f2\u3001\u5b88\u536b\u5bf9\u7b49\u4e0e\u76f2\u5408\u610f"),
    ("os-lobby", "\u5927\u5385\u63a5\u7ebf\u9762", "\u57ce\u5e02\u89c6\u56fe\u3001\u623f\u95f4\u9009\u62e9\u5668\u3001\u4f1a\u8bdd\u8f68\u8ff9\u4e0e\u534f\u8bae\u56fe"),
    ("os-residue", "\u6b8b\u7559\u9762", "\u5206\u8bca\u58f0\u660e\u3001\u7eed\u5934\u3001\u9000\u5f79\u4e0e\u6279\u6b21\u9762"),
    ("ledger-proposal", "\u63d0\u6848\u9762", "\u63d0\u6848\u3001\u8fdb\u5ea6\u3001\u95f8\u4e0e\u7b7e\u540d\u8fb9\u754c\u6301\u4e45\u5316"),
    ("ledger-datasub", "\u6570\u636e\u63d0\u4ea4\u9762", "\u63d0\u4ea4\u3001\u8986\u76d6\u53cc\u8bfb\u3001\u6708\u5ea6\u6eda\u52a8\u4e0e\u95f8\u6301\u4e45\u5316"),
    # R3660: five cheap os prefixes costed and graded in one window before any
    # row existed - os-gate 7/42 in 7.5s, os-runner 7/64 in 14.3s, os-state
    # 6/65 in 8.3s, os-category 6/36 in 3.1s and os-debt 7/44 in 5.7s once one
    # suite was repaired (it closed the live register at a literal round that
    # had aged past the row's own open round; the round is now derived from the
    # row being closed). os-suite is green 13/111 but costed 522.4s, so it was
    # deferred rather than squeezed in, and os-closeout stays out until its two
    # law-trailing asserts are repaired. No prefix collides with the 32 shipped.
    ("os-debt", "\u503a\u52a1\u9762", "\u503a\u52a1\u767b\u8bb0\u3001\u5173\u95ed\u95f8\u3001\u9648\u65e7\u5f00\u9879\u3001\u6761\u76ee\u552f\u4e00"),
    ("os-gate", "\u95f8\u95e8\u9762", "\u95f8\u95e8\u6f02\u79fb\u3001\u58f0\u660e\u8eab\u4efd\u3001\u9000\u5f79\u95f8\u3001\u8ffd\u52a0\u95f8"),
    ("os-runner", "\u8dd1\u8f6e\u9762", "\u8d85\u65f6\u5e3d\u3001\u4f59\u91cf\u3001\u4e2d\u6b62\u9762\u3001\u6ce8\u518c\u9762\u3001\u53c2\u6570\u95f8"),
    ("os-state", "\u72b6\u6001\u9762", "\u6298\u53e0\u3001\u6298\u53e0\u8dd1\u3001\u8bfb\u5199\u3001\u8ffd\u52a0\u3001\u5e8f\u53f7\u4e0e\u5f52\u6863"),
    ("os-category", "\u5206\u9875\u9762", "\u9000\u6b3e\u6708\u7a97\u3001\u4ef7\u683c/\u901f\u5ea6/\u5173\u6ce8/\u95ee\u7b54\u6708\u4efd\u677f\u3001\u5386\u53f2\u677f"),
    ("os-closeout", "\u6536\u53e3\u9762", "\u6536\u53e3\u8f66\u3001\u95e8\u9762\u7ec4\u5408\u3001\u8f7d\u4f53\u4e0e\u5bfc\u51fa\u5bf9\u7b49"),
    # R3664: twelve cheap ledger sub-prefixes costed and graded green in one
    # window before any row existed - settlement 2/14 in 0.4s, clawback 2/15
    # in 1.6s, effects 2/14, reports 2/14, coverageboard 2/14, companion
    # 2/14, devshare 2/14 in 1.0s, identity 2/14, incentive 2/14, metered
    # 2/14, venue 2/14 and props 2/14, i.e. 24 suites / 169 criteria together.
    # ledger-props is the near miss worth naming: it shares six characters
    # with the shipped ledger-proposal but neither string contains the other,
    # so the match sets stay disjoint. ledger-showcaseview is deliberately NOT
    # taken: the shipped ledger-showcase prefix would swallow its suites.
    ("ledger-settlement", "\u7ed3\u7b97\u9762", "\u7ed3\u7b97\u6279\u6b21\u3001\u51c0\u989d\u3001\u6279\u91cf\u843d\u8d26"),
    ("ledger-clawback", "\u8ffd\u7d22\u9762", "\u8ffd\u7d22\u3001\u51b2\u9500\u3001\u6708\u5ea6\u8fb9\u754c"),
    ("ledger-effects", "\u6548\u679c\u9762", "\u6548\u679c\u8d26\u3001\u5e42\u7b49\u4e0e\u6301\u4e45\u5316"),
    ("ledger-reports", "\u62a5\u8868\u9762", "\u62a5\u8868\u3001\u5bfc\u51fa\u9762\u4e0e\u6301\u4e45\u5316"),
    ("ledger-coverageboard", "\u8986\u76d6\u770b\u677f\u9762", "\u8986\u76d6\u770b\u677f\u3001\u805a\u5408\u4e0e\u6301\u4e45\u5316"),
    ("ledger-companion", "\u966a\u4f34\u9762", "\u966a\u4f34\u79ef\u5206\u3001\u65e5\u7a97\u4e0e\u6301\u4e45\u5316"),
    ("ledger-devshare", "\u5f00\u53d1\u8005\u5206\u6210\u9762", "\u5206\u6210\u3001\u6bd4\u4f8b\u4e0e\u6708\u5ea6\u6eda\u52a8"),
    ("ledger-identity", "\u8eab\u4efd\u9762", "\u8eab\u4efd\u8d26\u3001\u7ed1\u5b9a\u4e0e\u6301\u4e45\u5316"),
    ("ledger-incentive", "\u6fc0\u52b1\u9762", "\u6fc0\u52b1\u8d26\u3001\u4e0a\u9650\u4e0e\u6301\u4e45\u5316"),
    ("ledger-metered", "\u8ba1\u91cf\u9762", "\u8ba1\u91cf\u8d26\u3001\u8bfb\u6570\u4e0e\u6301\u4e45\u5316"),
    ("ledger-venue", "\u573a\u5730\u9762", "\u573a\u5730\u8d26\u3001\u9884\u7ea6\u4e0e\u6301\u4e45\u5316"),
    ("ledger-props", "\u9053\u5177\u9762", "\u9053\u5177\u8d26\u3001\u5e93\u5b58\u4e0e\u6301\u4e45\u5316"),
    # R3665: seventeen cheap prefixes taken in one pass. Sixteen were measured
    # green standalone before these rows existed (os-declaration 2/12 in 2.3s,
    # os-plain 2/12 in 2.1s, os-bare 2/12 in 2.5s, os-library 2/12 in 4.0s,
    # os-heartbeat 1/1 in 0.4s, os-census 1/7 in 0.1s and ten ledger pairs at
    # 2/14 apiece in ~0.4s); os-corpus came back RED on os-corpus-supply-chain
    # and went green once board_face_landing and this tool passed the gate's
    # own corpus census to ER.write - the same fix that restores the corpus
    # block on the CEO face. Together 32 suites / 204 criteria. No prefix is a
    # prefix of another (AC-W16C reads the shipped table).
    ("os-corpus", "\u8bed\u6599\u4f9b\u7ed9\u9762", "\u8bed\u6599\u666e\u67e5\u3001\u53ef\u8bfb\u8ba1\u6570\u4e0e\u53d1\u5e03\u5757\u8fb9\u754c"),
    ("os-declaration", "\u7533\u62a5\u9762", "\u7533\u62a5\u5199\u5668\u7a7a\u8f6c\u5bf9\u9f50\u4e0e\u65b9\u8a00\u4fdd\u5168"),
    ("os-plain", "\u5e73\u6587\u9762", "\u660e\u6587\u5bfc\u5165\u522b\u540d\u4e0e\u9017\u53f7\u7ed1\u5b9a\u95f8"),
    ("os-bare", "\u88f8\u5757\u9762", "\u88f8\u8bc1\u636e\u5806\u4e0e\u62d2\u7edd\u9762"),
    ("os-library", "\u5e93\u9762", "\u7533\u62a5\u65b9\u8a00\u904d\u5386\u4e0e\u5e93\u770b\u677f"),
    ("os-heartbeat", "\u5fc3\u8df3\u9762", "\u5fc3\u8df3\u884c"),
    ("os-census", "\u666e\u67e5\u9762", "NUL \u7c7b\u4e0e\u666e\u67e5\u5206\u7c7b"),
    ("ledger-collectibles", "\u6536\u85cf\u54c1\u9762", "\u6536\u85cf\u54c1\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-expedite", "\u52a0\u6025\u9762", "\u52a0\u6025\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-ads", "\u5e7f\u544a\u9762", "\u5e7f\u544a\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-observation", "\u89c2\u6d4b\u9762", "\u89c2\u6d4b\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-studio", "\u5de5\u4f5c\u5ba4\u9762", "\u5de5\u4f5c\u5ba4\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-growth", "\u589e\u957f\u9762", "\u589e\u957f\u5f52\u6863\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-tmarket", "\u7968\u5e02\u573a\u9762", "\u7968\u5e02\u573a\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-festival", "\u8282\u5e86\u9762", "\u8282\u5e86\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-showroom", "\u5c55\u9500\u9762", "\u5c55\u9500\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-sistercity", "\u53cb\u57ce\u9762", "\u53cb\u57ce\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-civicpersist", "\u516c\u6c11\u5b58\u7eed\u9762", "\u516c\u6c11\u5b58\u7eed\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-civicpoints", "\u516c\u6c11\u79ef\u5206\u9762", "\u516c\u6c11\u79ef\u5206\u8d26\u4e0e\u6301\u4e45\u5316"),
    ("ledger-monthly", "\u6708\u5ea6\u9762", "\u6708\u5ea6\u8d26\u4e0e\u8de8\u6708\u8fb9\u754c"),
    ("ledger-statsboard", "\u7edf\u8ba1\u770b\u677f\u9762", "\u7edf\u8ba1\u770b\u677f\u8d26\u4e0e\u6c47\u603b\u53e3\u5f84"),
    ("ledger-tmp", "\u4e34\u65f6\u9762", "\u4e34\u65f6\u8d26\u4e0e\u6e05\u7406\u53e3\u5f84"),
    ("os-stage", "OS \u9636\u6bb5\u9762", "\u9636\u6bb5\u63a8\u8fdb\u4e0e\u95e8\u63a7"),
    ("os-seed", "OS \u79cd\u5b50\u9762", "\u79cd\u5b50\u751f\u6210\u4e0e\u53ef\u590d\u73b0"),
    ("os-snapshot", "OS \u5feb\u7167\u9762", "\u5feb\u7167\u8bfb\u5199\u4e0e\u4e00\u81f4\u6027"),
    ("os-preview", "OS \u9884\u89c8\u9762", "\u9884\u89c8\u5199\u624b\u666e\u67e5\u4e0e\u9875\u9762\u53e3\u5f84"),
    ("os-logs", "OS \u65e5\u5fd7\u9762", "\u65e5\u5fd7\u6e05\u5355\u3001\u5de5\u5177\u5305\u3001\u8ffd\u52a0\u4e0e\u8f6e\u6b21\u5b64\u513f\u9762"),
    ("os-content", "OS \u5185\u5bb9\u9762", "content gate console"),
    ("os-archive", "OS \u5f52\u6863\u9762", "archive provenance"),
    ("os-backlog", "OS \u8ba4\u9886\u9762", "backlog fold"),
    ("os-one", "OS \u4e00\u6b21\u6027\u9762", "one off round scripts"),
    ("os-source", "OS \u6e90\u9762", "source bom scan"),
    ("os-machine", "OS \u673a\u5668\u9762", "machine gate"),
    ("os-exempt", "OS \u8c41\u514d\u9762", "exempt review"),
    ("os-append", "OS \u8ffd\u52a0\u9762", "append face"),
    ("os-refused", "OS \u62d2\u7edd\u9762", "refusal face"),
    ("os-publish", "OS \u53d1\u5e03\u9762", "publish face"),
    ("os-general", "OS \u901a\u7528\u9762", "general face"),
    ("os-parameter", "OS \u53c2\u6570\u9762", "parameter face"),
    ("os-own", "OS \u81ea\u6709\u9762", "own face suite group"),
    ("os-contract", "OS \u5951\u7ea6\u9762", "contract face"),
    ("os-single", "OS \u5355\u4ef6\u9762", "single face"),
    ("os-row", "OS \u884c\u9762", "row face"),
    ("os-money", "OS \u94b1\u9762", "money face"),
    # R3671: thirty-nine families whose legs were measured green standalone
    # BEFORE these rows existed - the single-suite board faces plus a few
    # few-suite groups (fold, leg, repin, retire, watch, refund, matrix,
    # orphan, first, sandbox, qa, comma, listing, market, relative,
    # ledger-census, reconcile-daily). Nine graded candidates REFUSED and were
    # therefore not taken: os-carrier, os-filing, os-journey, os-platform,
    # os-round, os-ugc, os-value, os-fold and os-face. Three candidate
    # prefixes were dropped for prefix overlap (os-log vs os-logs, os-pre vs
    # os-preview, os-run vs os-runner), which is the shipped law, not a miss.
    ("os-answer", "\u7b54\u590d\u4fee\u8ba2\u9762", "\u7b54\u590d\u4fee\u8ba2\u677f\u3001\u7248\u672c\u4fdd\u7559\u3001\u6301\u4e45\u5316"),
    ("os-board", "\u843d\u677f\u9762", "\u843d\u677f\u9875\u3001\u9762\u6d3e\u751f\u3001\u5e42\u7b49"),
    ("os-ceo", "CEO \u5361\u70b9\u9762", "CEO \u5361\u70b9\u6e05\u5355\u3001\u4e94\u4ef6\u7269\u7406\u4ef6\u3001\u53ea\u8bfb"),
    ("os-city", "\u57ce\u5e02\u9762", "\u57ce\u5e02\u9762\u62a5\u544a\u3001\u5c45\u6c11\u8bfb\u6570\u3001\u6d3e\u751f"),
    ("os-decwatermark", "\u51b3\u7b56\u6c34\u4f4d\u9762", "\u51b3\u7b56\u6c34\u4f4d\u3001\u5185\u5bb9\u5bfb\u5740\u3001\u589e\u91cf"),
    ("os-live", "\u5b9e\u8bc1\u9762", "\u5b9e\u51b5\u8bc1\u660e\u3001\u65f6\u95f4\u6233\u3001\u53ef\u590d\u6838"),
    ("os-membership", "\u4f1a\u5458\u9762\u62a5\u544a", "\u4f1a\u5458\u9762\u3001\u5230\u671f\u3001\u6a2a\u5e45"),
    ("os-payment", "\u652f\u4ed8\u9762\u62a5\u544a", "\u652f\u4ed8\u95f8\u62a5\u544a\u3001\u96f6\u80fd\u529b\u3001\u53ea\u8bfb"),
    ("os-price", "\u4ef7\u683c\u53cd\u5e94\u9762", "\u4ef7\u683c\u53cd\u5e94\u677f\u3001\u533a\u95f4\u3001\u6301\u4e45\u5316"),
    ("os-provider", "\u63d0\u4f9b\u65b9\u9762", "\u63d0\u4f9b\u65b9\u8eab\u4efd\u677f\u3001\u7f16\u53f7\u3001\u53ea\u8bfb"),
    ("os-public", "\u516c\u5f00\u6302\u724c\u9762", "\u516c\u5f00\u6302\u724c\u677f\u3001\u6761\u76ee\u3001\u6d3e\u751f"),
    ("os-purchase", "\u8d2d\u4e70\u6863\u6848\u9762", "\u8d2d\u4e70\u6863\u6848\u677f\u3001\u6761\u76ee\u3001\u6301\u4e45\u5316"),
    ("os-registry", "\u6ce8\u518c\u8868\u666e\u67e5\u9762", "\u6ce8\u518c\u8868\u666e\u67e5\u3001\u8ba1\u6570\u3001\u9489"),
    ("os-repeat", "\u91cd\u590d\u8d2d\u4e70\u9762", "\u91cd\u590d\u8d2d\u4e70\u677f\u3001\u5224\u636e\u3001\u53ea\u8bfb"),
    ("os-reply", "\u56de\u590d\u65f6\u5ef6\u9762", "\u56de\u590d\u65f6\u5ef6\u677f\u3001\u5206\u4f4d\u3001\u6301\u4e45\u5316"),
    ("os-retry", "\u91cd\u8bd5\u547d\u540d\u9762", "\u91cd\u8bd5\u547d\u540d\u3001\u547d\u540d\u5f8b\u3001\u53ea\u8bfb"),
    ("os-scan", "\u4e94\u9759\u626b\u63cf\u9762", "\u4e94\u9759\u626b\u63cf\u3001\u68c0\u51fa\u3001\u53ea\u8bfb"),
    ("os-search", "\u641c\u7d22\u9762", "\u641c\u7d22\u677f\u3001\u53e3\u5f84\u3001\u53ea\u8bfb"),
    ("os-shard", "\u5207\u7247\u8986\u76d6\u9762", "\u5207\u7247\u8986\u76d6\u3001\u65cf\u884c\u3001\u7b97\u672f"),
    ("os-ship", "\u53d1\u5e03\u6e05\u5355\u9762", "\u53d1\u5e03\u6e05\u5355\u3001\u6761\u76ee\u3001\u53ea\u8bfb"),
    ("os-similar", "\u76f8\u4f3c\u6302\u724c\u9762", "\u76f8\u4f3c\u6302\u724c\u677f\u3001\u5224\u636e\u3001\u53ea\u8bfb"),
    ("os-ticket", "\u5de5\u5355\u89c4\u6a21\u9762", "\u5de5\u5355\u89c4\u6a21\u677f\u3001\u5206\u6863\u3001\u6301\u4e45\u5316"),
    ("os-tree", "\u6811\u5feb\u7167\u9762", "\u6811\u5feb\u7167\u3001\u884c\u6570\u3001\u53ea\u8bfb"),
    ("os-leg", "\u817f\u9762", "\u817f\u5ba1\u8ba1\u3001\u817f\u5b88\u671b\u3001\u5934\u884c\u68c0\u67e5"),
    ("os-repin", "\u91cd\u9489\u9762", "\u91cd\u9489\u7a7a\u64cd\u4f5c\u5bf9\u4f4d\u3001\u884c\u5c3e\u65b9\u8a00\u3001\u65b9\u8a00\u4fdd\u6301"),
    ("os-retire", "\u9000\u4f11\u9762", "\u5019\u9009\u3001\u63a5\u53d7\u3001\u6267\u884c"),
    ("os-watch", "\u5b88\u671b\u9762", "\u7c7b\u522b\u6df7\u5408\u677f\u3001\u8f6c\u5316\u677f\u3001\u544a\u8b66\u677f"),
    ("os-refund", "\u9000\u6b3e\u9762", "\u7406\u7531\u677f\u3001\u655e\u53e3\u677f\u3001\u503e\u5411\u677f\u3001\u65f6\u5ef6\u677f"),
    ("os-matrix", "\u77e9\u9635\u9762", "\u6233\u6bd4\u5bf9\u3001\u8bc1\u636e\u5806\u4e00\u81f4\u3001\u6765\u6e90\u884c\u3001\u5b9e\u65f6\u6233"),
    ("os-orphan", "\u5b64\u513f\u9762", "\u8ffd\u8e2a\u3001\u63d0\u5347\u3001\u63d0\u5347\u53f0\u8d26\u3001\u63d0\u5347\u7ebf"),
    ("os-first", "\u9996\u5143\u9762", "\u9996\u5143\u8def\u5f84\u3001\u9996\u5143\u94fe\u3001\u8bb0\u5f55\u94fe"),
    ("os-sandbox", "\u6c99\u7bb1\u9762", "\u6c99\u7bb1\u67a2\u7ebd\u3001\u6c99\u7bb1\u5f00\u542f"),
    ("os-qa", "QA \u9762", "QA \u94fe\u3001QA \u65e5\u5fd7"),
    ("os-comma", "\u9017\u53f7\u7ed1\u5b9a\u9762", "\u7ed1\u7ebf\u3001\u6d88\u8d39\u7ebf\u3001\u5144\u5f1f\u9762\u3001\u8eab\u4efd\u9762\u6bd4\u5bf9\u3001\u884c\u6f02\u79fb"),
    ("os-listing", "\u6302\u724c\u9762", "\u4f4d\u6b21\u677f\u3001\u901f\u5ea6\u677f\u3001\u6d4f\u89c8\u677f\u3001\u4ef7\u53f2\u677f\u3001\u5143\u6570\u636e\u53f2\u677f"),
    ("os-market", "\u5e02\u573a\u9762", "\u5c0f\u65f6\u70ed\u56fe\u3001\u4ef7\u683c\u5206\u4f4d\u3001\u65e5\u62a5\u677f\u3001\u91cd\u6302\u6708\u677f\u3001\u63d0\u4f9b\u65b9\u6708\u677f"),
    ("os-relative", "\u76f8\u5bf9\u5bfc\u5165\u9762", "\u53d1\u5e03\u7ed1\u5b9a\u3001\u522b\u540d\u95f8\u3001\u6a21\u5757\u5b58\u5728\u9762\u3001\u8bed\u6599\u8303\u56f4\u3001\u5305\u5b58\u5728"),
    ("ledger-census", "\u53f0\u8d26\u666e\u67e5\u9762", "\u666e\u67e5\u8d1f\u4f8b\u3001\u57fa\u7ebf\u8ffd\u52a0"),
    ("reconcile-daily", "\u6bcf\u65e5\u5bf9\u8d26\u9762", "\u54e8\u5175\u3001\u753b\u50cf\u3001\u666e\u67e5"),
    # R3672: three families REFUSED at R3671 are repaired at birth (two suite
    # arms and one landed face), each graded green standalone before its row.
    ("os-value", "\u4ef7\u503c\u57df\u9762", "\u4ef7\u683c\u6bd4\u5bf9\u3001\u6743\u76ca\u3001\u6863\u4f4d\u3001\u552f\u4e00\u683c\u5f0f\u5668"),
    ("os-filing", "\u5907\u6848\u6e05\u5355\u9762", "\u6750\u6599\u3001\u9884\u5ba1\u3001\u65f6\u9650\u3001\u79bb\u7ebf\u6761\u76ee"),
    ("os-carrier", "\u8f7d\u4f53\u65b9\u8a00\u9762", "\u6362\u884c\u9489\u3001\u786c\u8bfb\u8005\u8868\u3001\u65b9\u8a00\u6f02\u79fb"),
    # R3673: the six REFUSED families the board left open are repaired at
    # birth (three suite arms, two registry declarations, two landed
    # faces) and each was graded green standalone before its row.
    ("os-platform", "\u5e73\u53f0\u5b9e\u65f6\u9762", "\u516b\u6247\u95e8\u3001\u5b9e\u65f6\u7aef\u53e3\u3001\u95e8\u9875\u81ea\u8bc1"),
    ("os-round", "\u8f6e\u8bc1\u636e\u9762", "\u8bc1\u636e\u6876\u3001\u5019\u9009\u8ba1\u6570\u3001\u5224\u636e\u4e0d\u52a8"),
    ("os-journey", "19.9 \u65c5\u7a0b\u9762", "\u516b\u6b65\u3001\u8f7d\u4f53\u4e00\u81f4\u3001\u53d1\u5e03\u590d\u68c0"),
    ("os-ugc", "UGC \u95f8\u62a5\u544a\u9762", "\u673a\u5668\u68c0\u67e5\u3001\u62d2\u6536\u547d\u540d\u3001\u53ea\u8bfb"),
    ("os-fold", "\u6298\u53e0\u9762", "\u642c\u5757\u56de\u6267\u3001\u653e\u5f03\u8d26\u76ee\u3001\u5355\u4e00\u8d70\u67e5"),
    ("os-face", "\u9762\u5b50\u626b\u63cf\u9762", "\u626b\u63cf\u9762\u3001\u8d70\u67e5\u9759\u6001\u3001\u8f7d\u4f53\u8f6e\u5ff5"),
    # R3674: 21 graded single-suite families. Every one was measured
    # green standalone (rc=0, empty red) BEFORE its row existed; the
    # guard text is derived from the suite name, not from a read of
    # each suite, and says so rather than pretending otherwise.
    ("start-all", "\u542f\u52a8\u5168\u68c0\u9762", "\u5168\u94fe\u542f\u52a8\u3001\u5c31\u7eea\u3001\u5165\u53e3\u81ea\u8bc1"),
    ("benchgate", "\u6807\u6746\u95f8\u9762", "\u6807\u6746\u5bf9\u7167\u3001\u95f8\u5224\u636e\u3001\u5206\u6570\u53e3\u5f84"),
    ("claim-census", "\u5ba3\u79f0\u666e\u67e5\u9762", "\u5ba3\u79f0\u8ba1\u6570\u3001\u6355\u83b7\u9762\u3001\u7834\u53e3\u70b9\u540d"),
    ("citymodel", "\u57ce\u5e02\u6a21\u578b\u9762", "\u57ce\u5e02\u72b6\u6001\u3001\u5c45\u6c11\u9762\u3001\u4e00\u81f4\u6027"),
    ("compliance", "\u5408\u89c4\u9762", "\u5408\u89c4\u6e05\u5355\u3001\u7ea2\u7ebf\u9879\u3001\u7559\u75d5"),
    ("birth-gate", "\u51fa\u751f\u95f8\u9762", "\u51fa\u751f\u5730\u62e6\u622a\u3001\u62d2\u7edd\u547d\u540d\u3001\u53ea\u8bfb"),
    ("os-log-floor", "\u65e5\u5fd7\u5730\u677f\u9762", "\u5730\u677f\u884c\u3001\u626b\u63cf\u9762\u3001\u53ea\u8bfb"),
    ("suite-matrix-discovery", "\u77e9\u9635\u53d1\u73b0\u9762", "\u53d1\u73b0\u884c\u3001\u6ce8\u518c\u8868\u540c\u6b65\u3001\u6587\u6863\u73b0\u884c"),
    ("schema-migrate", "\u6a21\u5f0f\u8fc1\u79fb\u9762", "\u8fc1\u79fb\u6b65\u9aa4\u3001\u56de\u6eda\u9762\u3001\u7248\u672c\u53e3\u5f84"),
    ("launcher-mutex", "\u542f\u52a8\u4e92\u65a5\u9762", "\u4e92\u65a5\u9501\u3001\u9648\u65e7\u9501\u3001\u552f\u4e00\u6267\u884c\u4f53"),
    ("kill-on-close", "\u5173\u7a97\u51fb\u6740\u9762", "\u5173\u7a97\u6e05\u7406\u3001\u5b50\u8fdb\u7a0b\u6811\u3001\u96f6\u6b8b\u7559"),
    ("opsreview", "\u8fd0\u7ef4\u8bc4\u5ba1\u9762", "\u8bc4\u5ba1\u9879\u3001\u5de1\u68c0\u53e3\u5f84\u3001\u7559\u75d5"),
    ("tourstate", "\u5de1\u6e38\u72b6\u6001\u9762", "\u72b6\u6001\u6301\u4e45\u3001\u6062\u590d\u9762\u3001\u53cc\u9009\u4e00\u81f4"),
    ("os-pre-commit-gate", "\u63d0\u4ea4\u524d\u95f8\u9762", "\u6682\u5b58\u9762\u3001\u95f8\u5224\u636e\u3001\u62d2\u7edd\u547d\u540d"),
    ("runner-profile-daily", "\u8dd1\u8005\u753b\u50cf\u65e5\u9762", "\u753b\u50cf\u6d3e\u751f\u3001\u65e5\u9762\u5237\u65b0\u3001\u4e00\u81f4"),
    ("fingerprint-regen", "\u6307\u7eb9\u91cd\u751f\u9762", "\u6307\u7eb9\u91cd\u7b97\u3001\u7a33\u5b9a\u9762\u3001\u6f02\u79fb\u70b9\u540d"),
    ("launcher-registry", "\u542f\u52a8\u6ce8\u518c\u9762", "\u6ce8\u518c\u8868\u8bfb\u3001\u6ce8\u518c\u9879\u3001\u53ef\u8bfb\u6027"),
    ("os-run-identity", "\u8f6e\u6b21\u8eab\u4efd\u9762", "\u8f6e\u6807\u3001tick\u3001\u540c\u4e00\u8f6e\u5b87\u5b99"),
    ("bind-site-scan", "\u4f4d\u70b9\u626b\u63cf\u9762", "\u7ed1\u5b9a\u4f4d\u70b9\u3001\u626b\u63cf\u9762\u3001\u53ea\u8bfb"),
    ("dual-track", "\u53cc\u8f68\u9762", "\u53cc\u8f68\u4ef6\u3001\u5bf9\u7167\u9762\u3001\u4e00\u81f4"),
    ("claims-view-parity", "\u5ba3\u79f0\u89c6\u56fe\u4e00\u81f4\u9762", "\u5ba3\u79f0\u6570\u3001\u89c6\u56fe\u9762\u3001\u7b49\u503c"),
    # R3675: the disk-text face was the one red family left from the R3671
    # grading and is now green at its birth site - two arms asked a contract
    # the ownership law (R3148/R3149) had already moved, so they now ask the
    # write face on an own target and the judge face of its real owner. The
    # whole patterns readability line was repaired the same way and its three
    # suites were measured green in 1.8s before these rows existed. Prefix
    # "os-artifact" and "os-patterns" each overlap no other family prefix.
    ("os-artifact", "OS \u4ea7\u7269\u9762", "\u76d8\u9762\u6587\u672c\u53ef\u8bfb\u6027\u3001\u6e32\u67d3\u62d2\u7edd\u3001\u96f6\u5b57\u8282\u5199\u5165"),
    ("os-patterns", "OS \u56fe\u6848\u9762", "\u6807\u7b7e\u4e0e\u975e\u6807\u7b7e\u6587\u672c\u3001\u6e32\u67d3\u6d88\u8d39\u8005\u3001\u53ef\u8bfb\u6027\u62d2\u7edd"),
    # R3686: one of the four candidate families from the 224 uncovered suites
    # was measured green; the other three were measured RED by the widen pass
    # and are therefore NOT declared here (see the board row for their names
    # and readings). Prefix "os-crawl" nests inside no other family prefix.
    ("os-crawl", "\u722c\u53d6\u961f\u5217\u9762", "\u722c\u53d6\u8bb0\u5f55\u3001\u722c\u53d6\u6267\u884c\u5668\u3001\u53ea\u8bfb\u8d26"),
    # R3687: all three families R3686 measured RED are green at their birth
    # sites (os-status-export 3/3 43.7s, preview-pair-census 1/1 60.7s,
    # face-pair-receipt 1/1 78.2s) after two registry rows were corrected to the
    # pin counts their suites actually grade and one suite stopped printing arm
    # counts where its row counts criteria. Declaring them needs a FULL
    # re-measure rather than a widen pass, because a page whose rows mix two
    # registry generations is refused by name (E_REGISTRY_DRIFT).
    # Prefixes nest inside no other family prefix. No registry total is written
    # in this comment: AC-BSRB1 reads this file for such a literal.
    ("os-status-export", "OS \u5bfc\u51fa\u65b0\u9c9c\u5ea6\u9762", "\u5bfc\u51fa\u65b0\u9c9c\u5ea6\u5224\u51b3\u3001\u9648\u65e7\u8bc1\u636e\u70b9\u540d\u3001CEO \u95e8\u9762\u5f53\u524d\u6027"),
    ("preview-pair-census", "\u914d\u5bf9\u666e\u67e5\u9762", "\u914d\u5bf9\u666e\u67e5\u3001\u540c\u8f6e\u4e0e\u540c\u63d0\u4ea4\u3001\u5386\u53f2\u5288\u5206"),
    ("face-pair-receipt", "\u9010\u9762\u914d\u5bf9\u56de\u6267\u9762", "\u9010\u9762\u56de\u6267\u3001\u6e32\u67d3\u6bd4\u5bf9\u3001\u53d1\u5e03\u901a\u9053"),
    # R3688: ledger-apimarket is the last wall (150 suites / 1194 criteria) and
    # cannot fit one window, so it is split by measured sub-prefix the same way
    # the ledger line was. These two legs were graded green standalone BEFORE
    # their rows existed: search 4 suites / 32 criteria in 1.2s, devboard 7/50
    # in 2.2s. They are the marketplace face a buyer actually touches - listing
    # discovery (paging, sort, stock filter) and the developer board that shows
    # the same market to the seller - so they are two rows, not one. Each prefix
    # overlaps no other family prefix.
    ("ledger-apimarket-search", "\u5546\u54c1\u68c0\u7d22\u9762", "\u68c0\u7d22\u3001\u5206\u9875\u3001\u6392\u5e8f\u3001\u5e93\u5b58\u8fc7\u6ee4"),
    ("ledger-apimarket-devboard", "\u5f00\u53d1\u8005\u770b\u677f\u9762", "\u770b\u677f\u3001\u6708\u805a\u5408\u3001\u8fb9\u754c\u4e0e\u95e8\u63a7\u6301\u4e45\u5316"),
    # R3689: the rest of the apimarket wall is cut the same measured way. All
    # four legs were graded green standalone BEFORE their rows existed: claim
    # 6 suites / 48 criteria in 2.0s, watch 4/32 in 1.7s, seller 23/185 in
    # 11.3s, refund 6/48 in 77.4s (one suite owns 74.6s of that). These are
    # the seller console and the after-sale faces - the claims a buyer files,
    # the refunds that follow, the watch list that brings them back and the
    # seller's own todo/quality/answer view. Each prefix overlaps no other
    # family prefix.
    ("ledger-apimarket-claim", "\u7ef4\u6743\u9762", "\u8bc9\u6c42\u3001\u5904\u7406\u3001\u64a4\u56de\u3001\u5907\u6ce8\u4e0e\u7b49\u5f85"),
    ("ledger-apimarket-refund", "\u5e02\u573a\u9000\u6b3e\u9762", "\u9000\u6b3e\u539f\u56e0\u3001\u655e\u53e3\u3001\u767b\u8bb0\u518c"),
    ("ledger-apimarket-watch", "\u5173\u6ce8\u9762", "\u5173\u6ce8\u8f6c\u5316\u3001\u63d0\u9192\u3001\u9884\u7b97"),
    ("ledger-apimarket-seller", "\u5356\u5bb6\u53f0\u9762", "\u5356\u5bb6\u5f85\u529e\u3001\u8d28\u91cf\u3001\u4f5c\u7b54\u3001\u6708\u805a\u5408"),
    # R3690: one level deeper into the same wall - what a buyer carries between
    # visits, the report workbench, and the two monthly views (category and
    # market) that both sides of the marketplace read. Each leg was graded
    # green standalone BEFORE its row existed: buyer 23/184 in 49.0s, report
    # 9/73 in 37.4s, category 13/104 in 7.7s, market 11/88 in 6.8s.
    ("ledger-apimarket-buyer", "\u4e70\u5bb6\u884c\u4e3a\u9762", "\u4e70\u5bb6\u753b\u50cf\u3001\u590d\u8d2d\u3001\u7559\u5b58\u3001\u5173\u6ce8\u4e0e\u63d0\u95ee\u6708\u805a\u5408"),
    ("ledger-apimarket-report", "\u62a5\u8868\u5de5\u4f5c\u53f0\u9762", "\u62a5\u8868\u3001\u5de5\u4f5c\u53f0\u3001\u53f0\u8d26\u4e0e\u6162\u7b54"),
    ("ledger-apimarket-category", "\u7c7b\u76ee\u6708\u62a5\u9762", "\u7c7b\u76ee\u9700\u6c42\u3001\u4ef7\u683c\u3001\u4f9b\u7ed9\u4e0e\u5173\u6ce8\u6708\u805a\u5408"),
    ("ledger-apimarket-market", "\u5e02\u573a\u6708\u62a5\u9762", "\u5e02\u573a\u7edf\u8ba1\u3001\u65e5\u62a5\u3001\u4f9b\u7ed9\u4e0e\u8f6c\u5316\u6708\u805a\u5408"),
    # R3691: the rest of the apimarket wall, cut by the faces its boards
    # already name - six grouped prefixes (price, rating, feed, listing,
    # provider, relist) plus 25 single-board families. All 31 legs were graded
    # green standalone BEFORE their rows existed (qa/round-R3691-plan.log,
    # 43 suites / 343 criteria in ~27s). The bare ledger-apimarket suite
    # (7 criteria) stays out: it is a prefix of every row here.
    ("ledger-apimarket-price", "\u4ef7\u683c\u56db\u770b\u9762", "\u4ef7\u683c\u5206\u4f4d\u3001\u6539\u4ef7\u3001\u4ef7\u68af\u3001\u4ef7\u6ce2\u52a8\u56db\u6761\u770b\u677f"),
    ("ledger-apimarket-rating", "\u8bc4\u5206\u56db\u770b\u9762", "\u8bc4\u5206\u805a\u5408\u3001\u8bc4\u5206\u6708\u3001\u8bc4\u5206\u56de\u590d\u65f6\u5ef6\u3001\u8bc4\u5206\u4fee\u8ba2"),
    ("ledger-apimarket-feed", "\u4fe1\u606f\u6d41\u4e09\u6708\u9762", "\u4fe1\u606f\u6d41\u5f00\u53d1\u3001\u6302\u724c\u3001\u6708\u4e09\u6761\u770b\u677f"),
    ("ledger-apimarket-listing", "\u6302\u724c\u4e09\u770b\u9762", "\u6302\u724c\u9700\u6c42\u3001\u4f4d\u7f6e\u3001\u901f\u5ea6\u4e09\u6761\u770b\u677f"),
    ("ledger-apimarket-provider", "\u4f9b\u7ed9\u65b9\u4e24\u9762", "\u4f9b\u7ed9\u65b9\u8eab\u4efd\u4e0e\u4f9b\u7ed9\u65b9\u4fee\u8ba2"),
    ("ledger-apimarket-relist", "\u91cd\u6302\u4e24\u9762", "\u91cd\u6302\u4e0e\u91cd\u6302\u7f3a\u53e3"),
    ("ledger-apimarket-activity", "\u53d1\u5e03\u6d3b\u6027\u9762", "\u5f00\u53d1\u53d1\u5e03\u6d3b\u6027"),
    ("ledger-apimarket-answerrev", "\u7b54\u590d\u4fee\u8ba2\u8f68\u8ff9\u9762", "\u5356\u5bb6\u7b54\u590d\u4fee\u8ba2\u8f68\u8ff9"),
    ("ledger-apimarket-attention", "\u5173\u6ce8\u5ea6\u9762", "\u6302\u724c\u5173\u6ce8\u5ea6"),
    ("ledger-apimarket-backlogmonths", "\u79ef\u538b\u6708\u9762", "\u79ef\u538b\u6309\u6708\u5206\u5e03"),
    ("ledger-apimarket-concentration", "\u96c6\u4e2d\u5ea6\u9762", "\u5356\u5bb6\u96c6\u4e2d\u5ea6"),
    ("ledger-apimarket-delist", "\u4e0b\u67b6\u9762", "\u4e0b\u67b6\u884c\u4e3a"),
    ("ledger-apimarket-devprofile", "\u5f00\u53d1\u6863\u6848\u9762", "\u5f00\u53d1\u8005\u6863\u6848"),
    ("ledger-apimarket-devsalespersist", "\u5f00\u53d1\u6210\u4ea4\u6301\u4e45\u9762", "\u5f00\u53d1\u6210\u4ea4\u6301\u4e45\u5316"),
    ("ledger-apimarket-discountmonths", "\u6298\u6263\u6708\u9762", "\u6298\u6263\u6309\u6708\u5206\u5e03"),
    ("ledger-apimarket-hourheatmap", "\u65f6\u6bb5\u70ed\u529b\u9762", "\u6210\u4ea4\u65f6\u6bb5\u70ed\u529b"),
    ("ledger-apimarket-metadata", "\u5143\u6570\u636e\u9762", "\u6302\u724c\u5143\u6570\u636e"),
    ("ledger-apimarket-persist", "\u6301\u4e45\u5316\u9762", "\u5e02\u573a\u6301\u4e45\u5316"),
    ("ledger-apimarket-purchasedossier", "\u8d2d\u4e70\u5377\u5b97\u9762", "\u4e70\u5bb6\u8d2d\u4e70\u5377\u5b97"),
    ("ledger-apimarket-qna", "\u95ee\u7b54\u9762", "\u5e02\u573a\u95ee\u7b54"),
    ("ledger-apimarket-questionmonths", "\u63d0\u95ee\u6708\u9762", "\u63d0\u95ee\u6309\u6708\u5206\u5e03"),
    ("ledger-apimarket-ratreply", "\u8bc4\u5206\u7b54\u590d\u9762", "\u8bc4\u5206\u7b54\u590d"),
    ("ledger-apimarket-repeatpurchase", "\u590d\u8d2d\u9762", "\u590d\u8d2d\u884c\u4e3a"),
    ("ledger-apimarket-replyrev", "\u56de\u590d\u4fee\u8ba2\u9762", "\u56de\u590d\u4fee\u8ba2"),
    ("ledger-apimarket-restock", "\u8865\u8d27\u9762", "\u8865\u8d27\u884c\u4e3a"),
    ("ledger-apimarket-revenuemonths", "\u8425\u6536\u6708\u9762", "\u8425\u6536\u6309\u6708\u5206\u5e03"),
    ("ledger-apimarket-reviewcycle", "\u8bc4\u4ef7\u5468\u671f\u9762", "\u8bc4\u4ef7\u5468\u671f"),
    ("ledger-apimarket-settlementcsv", "\u7ed3\u7b97\u5bfc\u51fa\u9762", "\u7ed3\u7b97 CSV \u5bfc\u51fa"),
    ("ledger-apimarket-similar", "\u76f8\u4f3c\u6302\u724c\u5339\u914d\u9762", "\u76f8\u4f3c\u6302\u724c\u5339\u914d"),
    ("ledger-apimarket-supply", "\u4f9b\u7ed9\u9762", "\u5f00\u53d1\u4f9b\u7ed9"),
    ("ledger-apimarket-ticketsize", "\u5ba2\u5355\u9762", "\u5ba2\u5355\u4ef7\u5206\u5e03"),
    # R3692: the two remaining walls were measured before one row was written.
    # The deep probe legs cost about 83s each (measured:
    # os-probe-seam-unnameable-part-joiner-escaped-scope 83.3s for 6 criteria),
    # so 53 probe suites do not fit a window; the shallow ones are cheap and
    # are taken here (2.3s, 2.9s, 10.7s, 23.5s, 42.4s, 0.2s), plus the one
    # os-suite board that ran in 3.0s. os-suite-closing-row-census was measured
    # rc=124 under a 240s leg cap, so it stays out by cost rather than choice.
    ("os-probe-seam-registry", "\u63a2\u9488\u6ce8\u518c\u8868\u9762", "\u63a2\u9488\u6ce8\u518c\u8868\u4e0e\u5e45\u9762\u3001\u5224\u636e\u6570\u4e00\u81f4"),
    ("os-probe-seam-fanout-map", "\u63a2\u9488\u6247\u51fa\u6620\u5c04\u9762", "\u63a2\u9488\u6247\u51fa\u5173\u7cfb\u56fe\u4e0e\u8c03\u7528\u70b9\u8986\u76d6"),
    ("os-probe-seam-forwarding-scope", "\u63a2\u9488\u8f6c\u53d1\u4f5c\u7528\u57df\u9762", "\u8f6c\u53d1\u7ed1\u5b9a\u7684\u4f5c\u7528\u57df\u5224\u5b9a"),
    ("os-probe-seam-lazy-scope", "\u63a2\u9488\u60f0\u6027\u4f5c\u7528\u57df\u9762", "\u60f0\u6027\u5bfc\u5165\u7684\u4f5c\u7528\u57df\u5224\u5b9a"),
    ("os-probe-seam-dynamic-import-scope", "\u63a2\u9488\u52a8\u6001\u5bfc\u5165\u4f5c\u7528\u57df\u9762", "\u52a8\u6001\u5bfc\u5165\u7684\u4f5c\u7528\u57df\u5224\u5b9a"),
    ("os-probe-seam-constant-binding-scope", "\u63a2\u9488\u5e38\u91cf\u7ed1\u5b9a\u4f5c\u7528\u57df\u9762", "\u5e38\u91cf\u7ed1\u5b9a\u7684\u4f5c\u7528\u57df\u5224\u5b9a"),
    ("os-suite-output-audit", "\u5957\u4ef6\u8f93\u51fa\u5ba1\u8ba1\u9762", "\u5957\u4ef6\u8f93\u51fa\u683c\u5f0f\u4e0e\u5ba1\u8ba1\u95f8"),
    # R3693: the two walls were priced leg by leg BEFORE any row was written
    # (tmp/probe_R3693_price.py, 45-120s hard cap, python -u). The constant and
    # name-binding shallow legs measured 0.3-0.5s each, so nineteen of them fit
    # one window; the import-alias subtree selected 20 suites and did not close
    # inside 45s, and the dialect group did not close inside 180s (3 of 5 legs),
    # so both stay out by cost. The os-suite matrix board measured 25.6s for 11
    # suites, so it is taken whole as one group.
    ("os-probe-seam-local-constant-scope", "\u5c40\u90e8\u5e38\u91cf\u4f5c\u7528\u57df\u9762", "\u5c40\u90e8\u5e38\u91cf\u7ed1\u5b9a\u7684\u4f5c\u7528\u57df\u5224\u5b9a"),
    ("os-probe-seam-subscript-container-scope", "\u4e0b\u6807\u5bb9\u5668\u4f5c\u7528\u57df\u9762", "\u4e0b\u6807\u5bb9\u5668\u7684\u540d\u5b57\u7ed1\u5b9a"),
    ("os-probe-seam-for-container-name", "\u5faa\u73af\u5bb9\u5668\u540d\u9762", "for \u5bb9\u5668\u540d\u7ed1\u5b9a"),
    ("os-probe-seam-annotated-constant-scope", "\u6ce8\u89e3\u5e38\u91cf\u4f5c\u7528\u57df\u9762", "\u6ce8\u89e3\u5e38\u91cf\u7684\u4f5c\u7528\u57df\u5224\u5b9a"),
    ("os-probe-seam-constant-alias-scope", "\u5e38\u91cf\u522b\u540d\u4f5c\u7528\u57df\u9762", "\u5e38\u91cf\u522b\u540d\u94fe\u7684\u4f5c\u7528\u57df"),
    ("os-probe-seam-nested-subscript-scope", "\u5d4c\u5957\u4e0b\u6807\u4f5c\u7528\u57df\u9762", "\u5d4c\u5957\u4e0b\u6807\u7684\u4f5c\u7528\u57df"),
    ("os-probe-seam-nested-key-binding-scope", "\u5d4c\u5957\u952e\u7ed1\u5b9a\u4f5c\u7528\u57df\u9762", "\u5d4c\u5957\u952e\u7ed1\u5b9a\u7684\u4f5c\u7528\u57df"),
    ("os-probe-seam-name-binding-scope-awareness", "\u540d\u7ed1\u5b9a\u4f5c\u7528\u57df\u610f\u8bc6\u9762", "\u540d\u7ed1\u5b9a\u4e0e\u4f5c\u7528\u57df\u8bc6\u522b"),
    ("os-probe-seam-name-binding-position-scope", "\u540d\u7ed1\u5b9a\u4f4d\u7f6e\u4f5c\u7528\u57df\u9762", "\u540d\u7ed1\u5b9a\u7684\u4f4d\u7f6e\u4f5c\u7528\u57df"),
    ("os-probe-seam-name-binding-control-flow-scope", "\u63a7\u5236\u6d41\u4f5c\u7528\u57df\u9762", "\u63a7\u5236\u6d41\u4e2d\u7684\u540d\u7ed1\u5b9a"),
    ("os-probe-seam-name-binding-control-flow-guard-scope", "\u63a7\u5236\u6d41\u5b88\u536b\u4f5c\u7528\u57df\u9762", "\u63a7\u5236\u6d41\u5b88\u536b\u7684\u4f5c\u7528\u57df"),
    ("os-probe-seam-name-binding-control-flow-guard-exhaustive", "\u5b88\u536b\u7a77\u5c3d\u9762", "\u63a7\u5236\u6d41\u5b88\u536b\u7684\u7a77\u5c3d\u5224\u5b9a"),
    ("os-probe-seam-name-binding-nested-exhaustive-path", "\u5d4c\u5957\u7a77\u5c3d\u8def\u5f84\u9762", "\u5d4c\u5957\u7a77\u5c3d\u8def\u5f84\u5224\u5b9a"),
    ("os-probe-seam-name-binding-nested-arm-mixed-scope", "\u5d4c\u5957\u6df7\u5408\u81c2\u4f5c\u7528\u57df\u9762", "\u5d4c\u5957\u6df7\u5408\u81c2\u7684\u4f5c\u7528\u57df"),
    ("os-probe-seam-name-binding-arm-mixed-residual-naming", "\u6df7\u5408\u81c2\u4f59\u540d\u9762", "\u6df7\u5408\u81c2\u7684\u6b8b\u4f59\u547d\u540d"),
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-chain", "\u6b8b\u4f59\u522b\u540d\u94fe\u9762", "\u6b8b\u4f59\u522b\u540d\u94fe"),
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-position", "\u6b8b\u4f59\u522b\u540d\u4f4d\u7f6e\u9762", "\u6b8b\u4f59\u522b\u540d\u7684\u4f4d\u7f6e"),
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-base", "\u522b\u540d\u5c5e\u6027\u57fa\u9762", "\u522b\u540d\u5c5e\u6027\u57fa\u5224\u5b9a"),
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-predicate", "\u522b\u540d\u5c5e\u6027\u8c13\u8bcd\u9762", "\u522b\u540d\u5c5e\u6027\u8c13\u8bcd\u5224\u5b9a"),
    ("os-suite-matrix-reconcile", "\u77e9\u9635\u5bf9\u8d26\u9762", "\u6c99\u7bb1\u5957\u4ef6\u77e9\u9635\u4e0e\u6ce8\u518c\u8868\u5bf9\u8d26"),
    # R3694: the probe tail that is still uncovered was priced leg by leg. The
    # twenty-suite alias chain costs about 25 minutes (one leg alone measured
    # 138.8s), so it stays out; these two prefixes are the only lawful ones
    # left that close inside two minutes, and neither nests in a landed prefix.
    ("os-probe-seam-unnameable-", "\u4e0d\u53ef\u547d\u540d\u5c3e\u9762", "\u6df1\u63a2\u9488\u4e0d\u53ef\u547d\u540d\u7684\u4e24\u652f\u5c3e"),
    ("os-probe-seam-alias-expression-scope", "\u522b\u540d\u8868\u8fbe\u5f0f\u9762", "\u522b\u540d\u8868\u8fbe\u5f0f\u7684\u4f5c\u7528\u57df"),
    # R3695: the twenty-suite alias chain is linear (every suite name is the
    # next one's prefix), so it is one family or none at all - a partial
    # declaration would block the ancestors above it for good. It is declared
    # alone in its own window because the deep legs cost about 25 minutes
    # together; the five dialect guards stay out for the next window.
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope", "\u522b\u540d\u5c5e\u6027\u5bfc\u5165\u94fe\u9762", "\u522b\u540d\u5c5e\u6027\u5bfc\u5165\u7684\u4f5c\u7528\u57df\u94fe"),
    # R3696: the five dialect guards are the last group the registry offers
    # that is not the bare ledger pair or the closing-row census. R3693 could
    # not close them inside a 180s cap (3 of 5 legs), which is the signature of
    # a prefix that the shipped run_family() cannot measure at all; the R3695
    # streaming driver carries it instead. The five suite names do not nest in
    # each other, and the prefix nests in none of the 240 landed rows.
    ("os-probe-seam-dialect-", "\u63a2\u9488\u65b9\u8a00\u5b88\u536b\u5c3e\u9762", "\u4e94\u6761\u65b9\u8a00\u5b88\u536b\u7684\u89e3\u6790\u5b88\u536b\u9762"),
)
LINKS = ("index.html", "lobby-session-trace.html", "ledger-reconcile-face.html")

SCOPE_RE = re.compile(
    r"^SHARD scope=SHARD registry_suites=(\d+) registry_criteria=(\d+) "
    r"selected=(\d+) selected_criteria=(\d+)", re.M)
ROW_RE = re.compile(
    r"^SHARD row (\S+) rc=(\d+) pass=(\d+) fail=(\d+)"
    r"(?: detail=(\S+))? "
    r"suite=(.*) crit=(\d+) ([\d.]+)s(?: timeout=yes)?$", re.M)
# AC-BSRB10 (R3081): this regex used to end at "elapsed=Ns$", which was true
# until R2919 appended crit_checked and R3081 appended crit_unchecked. Measured
# consequence: every shipped leg read "refused" while this file's own suite
# stayed green, because the suite built its fixture from the OLD row shape. The
# tail is optional on both sides so a leg from either era parses; a missing
# crit_unchecked is published as 0 WITH a seen flag rather than passed off as a
# measurement of zero.
CLOSE_RE = re.compile(
    r"^SHARD rc=(\d+) scope=SHARD selected=(\d+) executed=(\d+) green=(\d+) "
    r"criteria=(\d+) crit_mismatch=(\d+) elapsed=([\d.]+)s"
    r"(?: crit_checked=(\d+))?(?: crit_unchecked=(\d+))?$", re.M)


class Refuse(Exception):
    pass


def run_family(prefix):
    """AC-BSR1: run the shipped shard runner and keep its raw stdout."""
    cmd = [sys.executable, SHARD, "--match", prefix]
    proc = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT)
    text = proc.stdout.decode("utf-8", "replace")
    # the runner's rows are line-anchored, so CRLF must not defeat the anchors
    return proc.returncode, text.replace("\r\n", "\n").replace("\r", "\n")


def parse_family(key, prefix, guards, rc, out):
    resp = {"key": key, "match": prefix, "guards": guards, "rc": rc,
            "suites": [], "red": [], "parse": "ok"}
    scope = SCOPE_RE.search(out)
    close = CLOSE_RE.search(out)
    if not scope or not close:
        resp["parse"] = "refused"
        head = [l for l in out.splitlines() if l.strip()][:2]
        resp["reason"] = " / ".join(head)[:300]
        resp["selected"] = 0
        resp["selected_criteria"] = 0
        resp["executed"] = 0
        resp["green"] = 0
        resp["crit_mismatch"] = 0
        resp["crit_unchecked"] = 0
        resp["crit_unchecked_seen"] = 0
        resp["mismatch_names"] = []
        resp["elapsed_s"] = 0.0
        resp["registry_suites"] = 0
        resp["registry_criteria"] = 0
        return resp
    resp["registry_suites"] = int(scope.group(1))
    resp["registry_criteria"] = int(scope.group(2))
    resp["selected"] = int(close.group(2))
    resp["executed"] = int(close.group(3))
    resp["green"] = int(close.group(4))
    resp["selected_criteria"] = int(close.group(5))
    resp["crit_mismatch"] = int(close.group(6))
    resp["elapsed_s"] = float(close.group(7))
    # AC-BSRB10: the unchecked count is published only when the row carried it;
    # seen=0 says "this leg predates the field", never "zero unmeasured rows".
    if close.group(9) is None:
        resp["crit_unchecked"] = 0
        resp["crit_unchecked_seen"] = 0
    else:
        resp["crit_unchecked"] = int(close.group(9))
        resp["crit_unchecked_seen"] = 1
    for m in ROW_RE.finditer(out):
        row = {"label": m.group(1), "rc": int(m.group(2)),
               "pass": int(m.group(3)), "fail": int(m.group(4)),
               "detail": (m.group(5) or ""),
               "suite": m.group(6).strip(), "crit": int(m.group(7)),
               "elapsed_s": float(m.group(8))}
        resp["suites"].append(row)
        if row["rc"] != 0:
            resp["red"].append(row["label"])
    # R3699: the closing row counts a declared-vs-printed disagreement but the
    # runner names the units on its own disclosure line. Keeping the names in
    # the row is what lets the page name the debt instead of printing a bare
    # count, and the names are still derived from the leg rather than typed in.
    names = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("SHARD disclosure crit_mismatch="):
            names.extend([x for x in line.split("=", 1)[1].split(",") if x])
    resp["mismatch_names"] = names
    return resp


def unchecked_cell(fam):
    """AC-BSRB11 (R3082): one source for the page and the gate.

    A leg that predates crit_unchecked has seen=0 and must NOT print a measured
    zero -- the word says the family never declared, which is the honest read.
    """
    if fam.get("crit_unchecked_seen"):
        return "%d" % fam.get("crit_unchecked", 0)
    return "\u672a\u7533\u62a5"


def count_cell(row, field):
    """AC-BSRB12 (R3352): a pass/fail cell whose zero may be mere emptiness.

    The runner's pass=/fail= count lines that START with PASS/FAIL inside the
    suite body. A suite that prints ONE summary row (e.g. `SUITE PASS 55/55`
    and nothing else) yields no such line, so its 0 means "nothing was
    counted", not "nothing passed" -- printing a bare 0 beside `suite=PASS
    55/55` reads as a contradiction. detail=yes keeps its numbers; detail=none
    prints the same word unchecked_cell uses. A payload written before this
    field existed cannot say which case it is, so it keeps its number: the
    page is never retroactively re-read.
    """
    if row.get("detail") == "none":
        return "\u672a\u7533\u62a5"
    return "%d" % row.get(field, 0)


def build_payload(fams, round_label=None):
    """ONE derivation of the page from its family rows.

    A full run measures every family and calls this; an incremental widen
    reuses landed rows, measures only the new prefixes and calls the SAME
    function. Nothing outside this function carries a copy of the scope note
    or of the totals arithmetic - R3672: a tmp driver that did carry its own
    copy wrote one wrong character and the shipped check reddened with
    E_SCOPE_NOTE, so the duplicate string is removed at its birth site.
    """
    reg = {(f["registry_suites"], f["registry_criteria"]) for f in fams
           if f["parse"] == "ok"}
    # AC-BSR2: three families answer from ONE registry; disagreement is fatal.
    if len(reg) != 1:
        raise Refuse("E_REGISTRY_DRIFT families disagree on the registry "
                     "size: %s" % sorted(reg))
    suites, crit = reg.pop()
    total_sel = sum(f["selected"] for f in fams)
    total_crit = sum(f["selected_criteria"] for f in fams)
    red = [f["key"] for f in fams if f["rc"] != 0 or f["parse"] != "ok"]
    verdict = "PASS" if not red else "RED"
    payload = {
        "round": round_label or live_round(),
        "registry": {"suites": suites, "criteria": crit},
        "families": fams,
        "totals": {
            "families": len(fams),
            "green_families": len(fams) - len(red),
            "red_families": len(red),
            "selected": total_sel,
            "selected_criteria": total_crit,
            "uncovered_suites": suites - total_sel,
            "cover_pct": round(100.0 * total_sel / suites, 1) if suites else 0.0,
            "crit_mismatch": sum(f["crit_mismatch"] for f in fams),
            "crit_unchecked": sum(f.get("crit_unchecked", 0) for f in fams),
            "crit_unchecked_seen": sum(f.get("crit_unchecked_seen", 0)
                                       for f in fams),
        },
        "verdict": verdict,
        "not_the_battery": (
            "\u672c\u9875\u662f\u5206\u7247\uff0c\u4e0d\u662f\u5168\u91cf\u7535\u6c60\uff1a\u5b83\u53ea\u8dd1\u4e0b\u5217\u65cf\uff0c\u672a\u8986\u76d6\u7684 "
            "%d \u5957\u4ef6\u4ecd\u662f\u6b20\u8d26\u3002" % (suites - total_sel)),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    return payload


ROUND_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(R\d{4})\b")
FRESH_DAYS = 7


def round_dates():
    """AC-FULL4 (R3716): the date a round label belongs to, read from the log.

    A live record carries round LABELS ("R3709"), and a label alone cannot tell
    a reader how old the reading is. The carrier already dates every round --
    `state.json`'s log and the month archives open each narrative row with
    `YYYY-MM-DD R####` -- so the page derives age from that, never from a second
    hand-typed table. First mention wins (archives are read in order), because a
    later window may re-name an old round and that mention is not its birth.
    """
    pat = ROUND_DATE_RE
    out = {}
    texts = []
    try:
        with io.open(STATE, encoding="utf-8") as fh:
            texts.extend(json.load(fh).get("log") or [])
    except (IOError, ValueError):
        pass
    logs = os.path.join(ROOT, "logs")
    try:
        names = sorted(n for n in os.listdir(logs)
                       if n.startswith("state-log-archive-") and
                       n.endswith(".md"))
    except OSError:
        names = []
    for name in names:
        try:
            with io.open(os.path.join(logs, name), encoding="utf-8",
                         errors="replace") as fh:
                texts.extend(fh.read().splitlines())
        except OSError:
            continue
    for line in texts:
        found = pat.match(line.strip())
        if found and found.group(2) not in out:
            out[found.group(2)] = found.group(1)
    return out


def _days_between(older, newer):
    """Whole days from one YYYY-MM-DD to another; None if either is unusable."""
    try:
        a = time.strptime(older, "%Y-%m-%d")
        b = time.strptime(newer, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return int(round((time.mktime(b) - time.mktime(a)) / 86400.0))


def live_state(p):
    """AC-FULL1 (R3712): how much of this page was re-run against THIS tree.

    Derived only from the family rows, so the page and the gate cannot describe
    the same payload differently. `full` means every row carries a live record;
    `bad` are live rows that disagree and were not repaired, `fixed` are live
    rows that went red and came back. The rows themselves are returned (never
    serialized) so render_html can name what the gate counted.

    AC-FULL4 (R3716): a count of live rows answers "was it re-run", not "how
    long ago". Each row's newest round label is dated through round_dates() and
    the age is measured against the payload's own generated_at day, so the
    number decays as the tree ages instead of staying green forever. A row whose
    labels carry no date at all is not silently counted as fresh or as stale: it
    is returned in `undated` and the page must name it.
    """
    rows = p["families"]
    live = [f for f in rows if f.get("live")]
    bad = [f for f in live
           if not f["live"].get("equal") and not f["live"].get("repaired")]
    fixed = [f for f in live if f["live"].get("repaired")]
    asof = str(p.get("generated_at") or "")[:10]
    dates = round_dates()
    recent = []
    stale = []
    undated = []
    ages = []
    by_match = {}
    for f in live:
        labels = f["live"].get("rounds") or []
        seen = [dates[r] for r in labels if r in dates]
        if not seen:
            undated.append(f)
            continue
        age = _days_between(max(seen), asof)
        if age is None:
            undated.append(f)
            continue
        ages.append(age)
        by_match[f["match"]] = age
        if age <= FRESH_DAYS:
            recent.append(f)
        else:
            stale.append(f)
    # AC-FULL6 (R3717): the count said "all recent" and left the reader unable
    # to name which row goes stale first. The per-row ages are the same numbers
    # the count is summed from, so the table column, the sentence and the gate
    # cannot disagree; the oldest row is the first one carrying the maximum age,
    # so a tie resolves by row order rather than by chance.
    oldest_days = max(ages) if ages else None
    oldest = None
    for f in live:
        if by_match.get(f["match"]) == oldest_days:
            oldest = f
            break
    return {"n_live": len(live), "n_total": len(rows),
            "bad": bad, "fixed": fixed, "asof": asof,
            "n_recent": len(recent), "n_stale": len(stale),
            "undated": undated, "oldest_days": oldest_days,
            "oldest": oldest, "ages": by_match,
            "fresh_days": FRESH_DAYS,
            "full": len(rows) > 0 and len(live) == len(rows)}


def age_cell(fam, st):
    """AC-FULL6 (R3717): one source for the page cell and the gate.

    A row without a live record has no age and prints an em dash rather than a
    zero; a row whose labels the carrier log cannot date prints a question mark,
    because "unknown age" is not "fresh today". A row past the horizon is
    marked red, which is the point of the column: the reader can see which
    reading goes stale first instead of reading a single reassuring total.
    """
    if not fam.get("live"):
        return "<td class=\"n\">\u2014</td>"
    age = st["ages"].get(fam["match"])
    if age is None:
        return "<td class=\"n red\">?</td>"
    cls = "n red" if age > st["fresh_days"] else "n"
    return "<td class=\"%s\">%d \u5929</td>" % (cls, age)


SUITE_MATRIX = os.path.join(ROOT, "state", "suite-matrix.json")


def suite_paths():
    """AC-FULL7 (R3718): label -> the file that carries the suite.

    The label to file map is the shard runner's OWN registry (rows of
    label/rel/crit read from src/sandbox/reconcile_all.py), loaded through
    `battery_shard.registry()` instead of a second copy of the table: a metric
    that counted commits against a hand-kept map would describe a different
    tree than the one the families run. The matrix document is the fallback,
    because it is a rendered view of the same registry.
    """
    out = {}
    rows, base = [], os.path.join(ROOT, "src", "sandbox")
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "_bs_registry_for_drift", os.path.join(HERE, "battery_shard.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        rows, base, _cap, _overrides = mod.registry()
    except Exception:
        rows = []
    for row in rows:
        label, rel = row[0], row[1]
        out[label] = os.path.relpath(os.path.join(base, rel),
                                     ROOT).replace("\\", "/")
    if out:
        return out
    try:
        fh = io.open(SUITE_MATRIX, encoding="utf-8", errors="replace")
    except IOError:
        return out
    with fh:
        for line in fh:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) == 6 and cells[2].endswith(".py") and cells[1]:
                out[cells[1]] = "src/sandbox/" + cells[2]
    return out


_READS = {}
VENDOR_DIRS = (".venv", "site-packages", "node_modules", "__pycache__")


def _file_reads(rel, existing, mods):
    """AC-FULL9 (R3719): the direct read set of one repo file.

    The file itself, the repo modules it imports, and the repo paths it names
    as string literals (which is how a suite names the exports, ledgers and
    JSON faces it grades). One file only -- the caller closes over it.
    """
    seen = set([rel])
    try:
        src = io.open(os.path.join(ROOT, rel), encoding="utf-8",
                      errors="replace").read()
        tree = ast.parse(src)
    except (IOError, SyntaxError, ValueError):
        return seen
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[-1] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module.split(".")[-1]]
        for nm in names:
            seen.update(mods.get(nm, []))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and len(node.value) < 200:
            cand = node.value.replace("\\", "/").lstrip("./")
            if cand in existing:
                seen.add(cand)
    return seen


def suite_reads():
    """AC-FULL7 (R3718) + AC-FULL9 (R3719): what a suite reads, statically.

    R3718 counted the suite file, the modules it imports DIRECTLY and the repo
    paths it names. A module a suite imports imports further modules, and those
    are read too, so that number was a lower bound by construction. R3719
    closes over it: every repo .py file that joins the set is expanded in turn
    until the set stops growing, so the set is the transitive read closure and
    can only be equal to or larger than the direct one. Paths built at runtime
    still cannot be seen here, and the page states that limit.
    """
    if _READS:
        return _READS
    paths = suite_paths()
    mods = {}
    existing = set()
    for root, dirs, files in os.walk(ROOT):
        # R3719: imports are matched by module basename, so a vendored tree
        # called .venv or site-packages answers to the same names as the repo's
        # own modules ('json', 'server', 'utils') and used to be pulled into
        # the read set. Git does not track those files, so counting them was
        # noise; the set is repo-only from here.
        dirs[:] = [d for d in dirs
                   if d not in VENDOR_DIRS and d != ".git"]
        for name in files:
            rel = os.path.relpath(os.path.join(root, name),
                                  ROOT).replace("\\", "/")
            existing.add(rel)
            if name.endswith(".py"):
                mods.setdefault(name[:-3], []).append(rel)
    for label, rel in paths.items():
        seen = set()
        done = set()
        todo = [rel]
        while todo:
            cur = todo.pop()
            # R3719: membership is not expansion. The first draft skipped any
            # file already in `seen`, which is every file a previous step had
            # just added, so no module was ever expanded and the closure came
            # out exactly as wide as the direct set (control read 0 grown).
            if cur in done:
                continue
            done.add(cur)
            got = _file_reads(cur, existing, mods)
            fresh = got - seen
            seen |= got
            todo.extend(sorted(p for p in fresh if p.endswith(".py")))
        _READS[label] = seen
    return _READS


def commits_since(since):
    """AC-FULL7 (R3718): one git call for the whole page.

    Returns [(YYYY-MM-DD, [repo paths])] for every commit dated on or after
    `since`. Only the file names are needed, so the log is asked for names and
    a short date; the marker byte keeps one commit's rows attached to it.
    """
    cmd = ["git", "-C", ROOT, "log", "--since=" + since, "--name-only",
           "--date=short", "--pretty=format:%x01%ad"]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL)
    except OSError:
        return []
    text = proc.stdout.decode("utf-8", "replace")
    out = []
    cur = None
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.startswith("\x01"):
            cur = [line[1:].strip(), []]
            out.append(cur)
        elif line.strip() and cur is not None:
            cur[1].append(line.strip())
    return [(d, files) for d, files in out]


def drift_counts(p):
    """AC-FULL7 (R3718): how much changed under a family since it was measured.

    Age answers "how long ago"; the next question is "what moved". A family's
    suites are files in this tree, so the number of commits dated AFTER the
    family's newest live round that touch one of those files is a reading of
    that, derived from git and from the landed rows -- never typed in. A row
    without a live record has no date to measure from and gets None; a family
    whose labels the matrix cannot map keeps its count over the mapped ones and
    its unmapped label count is returned for the page to state.
    """
    dates = round_dates()
    reads = suite_reads()
    per_fam = {}
    per_fam_unmapped = {}
    oldest = None
    for f in p["families"]:
        if not f.get("live"):
            continue
        labels = f["live"].get("rounds") or []
        seen = [dates[r] for r in labels if r in dates]
        if not seen:
            continue
        day = max(seen)
        files = set()
        for lbl in f["suites"]:
            got = reads.get(lbl["label"])
            if got:
                files |= got
            else:
                per_fam_unmapped[f["match"]] = per_fam_unmapped.get(
                    f["match"], 0) + 1
        per_fam[f["match"]] = [files, day]
        if oldest is None or day < oldest:
            oldest = day
    commits = commits_since(oldest) if oldest else []
    fmap = {m: v[0] for m, v in per_fam.items()}
    daymap = {m: v[1] for m, v in per_fam.items()}
    out = {}
    for m, files in fmap.items():
        day = daymap[m]
        out[m] = sum(1 for cday, cfiles in commits
                     if cday > day and any(cf in files for cf in cfiles))
    # AC-FULL9 (R3719): the count above is only as wide as the set it was
    # measured over, so the size of that set rides along and is printed next to
    # the number. A family whose labels all fail to map has an empty set and
    # must print a question mark rather than a zero.
    reads_n = {m: len(v[0]) for m, v in per_fam.items()}
    return {"counts": out, "reads": reads_n, "unmapped": per_fam_unmapped,
            "since": oldest, "n_commits": len(commits)}


def annotate_drift(p):
    """AC-FULL7 (R3718): write the reading onto the rows, one place.

    The gate must stay hermetic (it never runs git), so the drift is measured
    here, at build time, and stored per row; the gate and the page both read
    that one field. Returns the counts it wrote so the caller can print them.
    """
    got = drift_counts(p)
    for f in p["families"]:
        if f.get("live") and f["match"] in got["counts"]:
            f["drift"] = got["counts"][f["match"]]
            f["drift_unmapped"] = got["unmapped"].get(f["match"], 0)
            f["reads"] = got["reads"].get(f["match"], 0)
    return got


def drift_state(p):
    """One source for the page cell, the sentence and the gate.

    The ranking is the row with the most commits since its own measurement;
    ties resolve by row order, the same rule the oldest-row rule uses, so the
    named family cannot depend on dict ordering. A page whose live rows carry
    no drift reading at all is a page that cannot answer the question, and
    `n_scored` is what lets the gate say so instead of ignoring it.
    """
    live = [f for f in p["families"] if f.get("live")]
    vals = {f["match"]: f.get("drift") for f in live}
    top = None
    best = None
    for f in live:
        d = f.get("drift")
        if d is None:
            continue
        if best is None or d > best:
            best = d
            top = f
    return {"values": vals, "top": top, "top_count": best,
            "reads_top": (top.get("reads") if top is not None else None),
            "n_scored": sum(1 for v in vals.values() if v is not None)}


def drift_cell(fam, st):
    """AC-FULL7 (R3718) + AC-FULL9 (R3719): the per-row commits-since cell.

    A row with no live record has no measurement date and prints an em dash; a
    row whose drift was never measured prints a question mark rather than a
    zero, because "unmeasured" is not "nothing changed". R3719 adds the width
    of the read set the number was measured over, so a reader can tell a "0"
    over 33 files from a "0" over 3, and a family with no mapped suite prints
    the question mark instead of a zero.
    """
    if not fam.get("live"):
        return "<td class=\"n\">\u2014</td>"
    n = st["values"].get(fam["match"])
    if n is None:
        return "<td class=\"n red\">?</td>"
    files = fam.get("reads") or 0
    if not files:
        return "<td class=\"n red\">%d<span class=\"sub\">?</span></td>" % n
    return ("<td class=\"%s\">%d<span class=\"sub\">\u00b7%d \u6587\u4ef6"
            "</span></td>" % ("n red" if n else "n", n, files))


def measure(round_label=None):
    fams = []
    for prefix, key, guards in FAMILIES:
        rc, out = run_family(prefix)
        fam = parse_family(key, prefix, guards, rc, out)
        fams.append(fam)
        print("BSR family %s rc=%d selected=%d green=%d criteria=%d %.1fs"
              % (key, fam["rc"], fam["selected"], fam["green"],
                 fam["selected_criteria"], fam["elapsed_s"]))
    return build_payload(fams, round_label)


def render_html(p):
    t = p["totals"]
    reg = p["registry"]
    out = []
    a = out.append
    a("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">")
    a("<title>BigDomain \u5206\u7247\u7535\u6c60\u9762 %s</title>" % p["round"])
    a("<style>body{font-family:system-ui,'Microsoft YaHei',sans-serif;"
      "margin:28px;max-width:1000px;line-height:1.6;color:#222}"
      "h1{font-size:22px;margin:0 0 6px}h2{font-size:16px;margin:22px 0 8px;"
      "border-bottom:1px solid #ddd;padding-bottom:4px}"
      "table{border-collapse:collapse;width:100%;font-size:13px}"
      "th,td{border:1px solid #ddd;padding:5px 7px;text-align:left}"
      "th{background:#f4f4f4}td.n{text-align:right;font-variant-numeric:tabular-nums}"
      ".pass{color:#0a6b28;font-weight:600}.red{color:#a11;font-weight:600}"
      ".sub{color:#888;font-size:11px;margin-left:2px;font-weight:400}"
      ".note{background:#fbf7e6;border-left:4px solid #d9b74a;padding:9px 12px;"
      "margin:12px 0;font-size:13px}code{background:#f2f2f2;padding:1px 4px}"
      "</style></head><body>")
    a("<h1>BigDomain \u5206\u7247\u7535\u6c60\u9762 \u00b7 %s</h1>" % p["round"])
    a("<div>\u6e32\u67d3\u81ea <code>tools/battery_shard_report.py</code>"
      "\uff08\u8dd1 <code>tools/battery_shard.py</code> \u7684\u771f\u5b9e stdout\uff09\u00b7 %s</div>"
      % p["generated_at"])
    a("<div class=\"note\"><b>%s</b><br>\u5168\u8868\u518c %d \u5957\u4ef6 / %d \u5224\u636e\uff1b\u672c\u9875\u8986\u76d6 %d \u5957\u4ef6 / "
      "%d \u5224\u636e\uff08%.1f%%\uff09\uff0c\u672a\u8986\u76d6 %d \u5957\u4ef6\u3002<br>\u5206\u7247\u4e0d\u6784\u6210\u7535\u6c60\u8986\u76d6\u2014\u2014"
      "<code>battery_shard.py</code> \u81ea\u5df1\u62d2\u7edd <code>--claim full</code>\u3002</div>"
      % (p["not_the_battery"], reg["suites"], reg["criteria"], t["selected"],
         t["selected_criteria"], t["cover_pct"], t["uncovered_suites"]))
    a("<h2>\u7ed3\u8bba</h2>")
    cls = "pass" if p["verdict"] == "PASS" else "red"
    a("<p>VERDICT <span class=\"%s\">%s</span> \u00b7 \u7eff\u65cf %d / %d \u00b7 "
      "\u65cf\u5185\u5957\u4ef6 %d / %d \u6267\u884c\u7eff \u00b7 \u5224\u636e %d \u00b7 \u5224\u636e\u6570\u4e0d\u4e00\u81f4 %d \u00b7 "
      "\u672a\u6bd4\u8f83\u5224\u636e %d\uff08%d/%d \u65cf\u5df2\u7533\u62a5\uff09</p>"
      % (cls, p["verdict"], t["green_families"], t["families"],
         sum(f["green"] for f in p["families"]),
         sum(f["executed"] for f in p["families"]),
         t["selected_criteria"], t["crit_mismatch"],
         t["crit_unchecked"], t["crit_unchecked_seen"], t["families"]))
    # R3700: a landed row is a reading taken when the family last ran, and a
    # family can go red between landings -- os-heartbeat did exactly that for
    # nine rounds. The rows re-run live carry that fact, so the face says how
    # many were re-checked and names any that disagreed or had to be cured.
    #
    # AC-FULL1 (R3712): once EVERY row carries a live record the face can say
    # the stronger fact instead of leaving "N / M" for a reader to interpret,
    # so it says it in a block whose two counts are re-read by check_payload.
    st = live_state(p)
    dst = drift_state(p)
    if st["n_live"]:
        bad = st["bad"]
        fixed = st["fixed"]
        parts = []
        if bad:
            parts.append("%d \u65cf\u4e0d\u4e00\u81f4\u3001" % len(bad) + "\u3001".join(
                "<code>%s</code>\uff08%s\uff09" % (f["key"],
                                                  f["live"].get("found") or "?")
                for f in bad))
        if fixed:
            parts.append("%d \u65cf\u73b0\u6d4b\u66fe\u7ea2\uff0c\u5df2\u5c31\u5730\u4fee\u590d\u3001" % len(fixed)
                         + "\u3001".join(
                "<code>%s</code>\uff08%s\uff09" % (f["key"],
                                                  f["live"].get("found") or "?")
                for f in fixed))
        if st["full"]:
            a("<div class=\"note\" id=\"live-full\" data-live=\"%d\" "
              "data-total=\"%d\"><b>\u5168\u91cf\u5b9e\u6d4b</b>\uff1a"
              "\u5168\u90e8 %d \u65cf\uff08\u672c\u9875\u5171 %d \u65cf\uff09"
              "\u5747\u5df2\u6309\u843d\u5730\u8bfb\u6570\u5728\u672c\u6811\u91cd"
              "\u8dd1\u6bd4\u5bf9\uff0c%s\u3002</div>"
              % (st["n_live"], st["n_total"], st["n_live"], st["n_total"],
                 ("\u5176\u4e2d " + "\uff1b".join(parts)) if parts
                 else "\u96f6\u5dee\u5f02"))
        else:
            a("<div class=\"note\"><b>\u5b9e\u6d4b\u590d\u6838</b>\uff1a%d / %d \u65cf\u5df2\u6309"
              "\u843d\u5730\u8bfb\u6570\u5728\u540e\u7eed\u7a97\u53e3\u91cd\u8dd1\u6bd4\u5bf9%s\u3002"
              "\u672a\u590d\u6838\u7684\u65cf\u4ecd\u6301\u843d\u5730\u8bfb\u6570\u3002</div>"
              % (st["n_live"], st["n_total"],
                 ("\uff1a" + "\uff1b".join(parts)) if parts
                 else "\uff0c\u5168\u90e8\u4e00\u81f4"))
        # AC-FULL4 (R3716): "N / M re-run" says nothing about WHEN, and a page
        # that can only answer "all of them" goes on answering it forever. The
        # age comes from the round labels dated by the carrier's own log rows,
        # and it is printed with the counts in data attributes so the gate can
        # re-read them instead of trusting the sentence.
        age_tail = []
        if st["n_stale"]:
            age_tail.append("%d \u65cf\u8bfb\u6570\u66f4\u65e9"
                            "\uff08\u6700\u65e7 %s \u5929\uff09"
                            % (st["n_stale"], st["oldest_days"]))
        if st["undated"]:
            age_tail.append("%d \u65cf\u65e0\u6cd5\u5b9a\u65e5"
                            "\uff08%s\uff09"
                            % (len(st["undated"]),
                               "\u3001".join("<code>%s</code>" % f["key"]
                                            for f in st["undated"])))
        oldest_key = st["oldest"]["key"] if st["oldest"] else ""
        oldest_days = st["oldest_days"] if st["oldest_days"] is not None else -1
        # AC-FULL6 (R3717): a total answers "is anything stale"; the reader's
        # actual question is "what goes stale first". The oldest row is named
        # with its age, and both are carried in data attributes so the gate
        # re-reads the same two values rather than trusting this sentence.
        oldest_tail = ("\uff1b\u6700\u65e7\u7684\u4e00\u65cf "
                       "<code>%s</code> \u5df2 %d \u5929"
                       % (oldest_key, oldest_days)) if st["oldest"] else ""
        if st["n_recent"] == st["n_live"]:
            fresh_text = ("<b>\u65b0\u9c9c\u5ea6</b>\uff1a\u5168\u90e8 %d \u65cf"
                          "\u7684\u5b9e\u6d4b\u8bfb\u6570\u8ddd %s \u5747\u5728 %d \u5929"
                          "\u5185%s\u3002"
                          % (st["n_live"], st["asof"], st["fresh_days"],
                             oldest_tail))
        else:
            fresh_text = ("<b>\u65b0\u9c9c\u5ea6</b>\uff1a\u5176\u4e2d %d / %d \u65cf"
                          "\u7684\u5b9e\u6d4b\u8bfb\u6570\u8ddd %s \u4e0d\u8d85\u8fc7 "
                          "%d \u5929%s%s\u3002"
                          % (st["n_recent"], st["n_live"], st["asof"],
                             st["fresh_days"],
                             ("\uff1b" + "\uff1b".join(age_tail))
                             if age_tail else "", oldest_tail))
        # AC-FULL8 (R3718): age tells the reader how long ago a family ran; it
        # cannot tell them what moved since. The row with the most commits
        # touching its own suite files is named here, and both values ride in
        # data attributes so the gate re-reads them instead of the sentence.
        drift_top = dst["top"]
        drift_tail = ""
        if drift_top is not None:
            drift_tail = ("\uff1b\u4e0b\u4e00\u4ef6\u8be5\u91cd\u6d4b\u7684\u65cf "
                          "<code>%s</code>\uff1a\u81ea\u5b83\u4e0a\u6b21\u590d\u6d4b"
                          "\u540e\u53c8\u6709 %d \u4e2a\u63d0\u4ea4\u6539\u52a8\u4e86"
                          "\u5b83\u8bfb\u7684 %d \u4e2a\u6587\u4ef6"
                          % (drift_top["key"], dst["top_count"],
                             dst.get("reads_top") or 0))
        a("<div class=\"note\" id=\"live-fresh\" data-recent=\"%d\" "
          "data-total=\"%d\" data-asof=\"%s\" data-fresh-days=\"%d\" "
          "data-oldest=\"%d\" data-oldest-key=\"%s\" "
          "data-drift-top=\"%d\" data-drift-top-key=\"%s\" "
          "data-reads-top=\"%d\" data-reads-top-key=\"%s\">"
          "%s%s</div>"
          % (st["n_recent"], st["n_live"], st["asof"], st["fresh_days"],
             oldest_days, oldest_key,
             dst["top_count"] if dst["top_count"] is not None else -1,
             drift_top["key"] if drift_top else "",
             dst["reads_top"] if dst["reads_top"] is not None else -1,
             drift_top["key"] if drift_top else "",
             fresh_text, drift_tail))
    # R3699: the closing count above says how many declared-vs-printed
    # disagreements exist; naming them on the face is what makes the number
    # auditable rather than a footnote a reader cannot act on.
    debt = [f for f in p["families"] if f.get("crit_mismatch")]
    if debt:
        over = 0
        named = 0
        items = []
        for f in debt:
            names = f.get("mismatch_names") or []
            named += len(names)
            for nm in names:
                try:
                    right = nm.split(":", 1)[1]
                    printed, declared = right.split("!=", 1)
                    over += int(declared) - int(printed)
                except (IndexError, ValueError):
                    pass
            items.append("<li><code>%s</code> %s\uff1a%s</li>"
                         % (f["match"], f["key"],
                            ("\u3001".join("<code>%s</code>" % n for n in names)
                             if names else
                             "<i>\u540d\u5355\u672a\u91c7\u96c6</i>")))
        a("<div class=\"note\"><b>\u58f0\u660e\u53e3\u5f84\u503a</b>\uff1a%d \u65cf\u7684"
          "\u7533\u62a5\u5224\u636e\u6570\u4e0e\u5957\u4ef6\u5b9e\u6253\u4e0d\u4e00\u81f4%s"
          "<ul>%s</ul></div>"
          % (len(debt),
             ("\uff0c\u5408\u8ba1\u591a\u8ba1 %d \u5224\u636e\uff08\u9875\u9762"
              "\u5224\u636e\u603b\u6570\u6309\u7533\u62a5\u8ba1\uff09" % over)
             if named else "",
             "".join(items)))
    a("<h2>\u65cf\u8bfb\u6570</h2><table><tr><th>\u65cf</th><th>\u6807\u7b7e\u524d\u7f00</th><th>\u5b88\u62a4\u9762</th>"
      "<th>rc</th><th>\u5957\u4ef6</th><th>\u5224\u636e</th><th>\u672a\u6bd4\u8f83</th><th>\u7eff/\u6267\u884c</th><th>\u8017\u65f6</th>"
      "<th>\u8ddd\u590d\u6d4b</th><th>\u81ea\u590d\u6d4b\u540e\u63d0\u4ea4 / \u8bfb\u96c6</th><th>\u7ed3\u8bba</th></tr>")
    for f in p["families"]:
        ok = f["rc"] == 0 and f["parse"] == "ok"
        a("<tr><td>%s</td><td><code>%s</code></td><td>%s</td>"
          "<td class=\"n\">%d</td><td class=\"n\">%d</td><td class=\"n\">%d</td>"
          "<td class=\"n\">%s</td><td class=\"n\">%d / %d</td><td class=\"n\">%.1fs</td>"
          "%s%s"
          "<td class=\"%s\">%s</td></tr>"
          % (f["key"], f["match"], f["guards"], f["rc"], f["selected"],
             f["selected_criteria"], unchecked_cell(f), f["green"], f["executed"],
             f["elapsed_s"], age_cell(f, st), drift_cell(f, dst),
             "pass" if ok else "red",
             "GREEN" if ok else "RED"))
    a("</table>")
    a("<h2>\u9010\u5957\u4ef6\u884c</h2>")
    for f in p["families"]:
        a("<h3 style=\"font-size:14px;margin:16px 0 6px\">%s "
          "\uff08%d \u884c\uff09</h3>" % (f["key"], len(f["suites"])))
        a("<table><tr><th>\u6807\u7b7e</th><th>rc</th><th>pass</th><th>fail</th>"
          "<th>\u5957\u4ef6\u81ea\u62a5</th><th>\u5224\u636e</th><th>\u79d2</th></tr>")
        for r in f["suites"]:
            a("<tr><td><code>%s</code></td><td class=\"n\">%d</td>"
              "<td class=\"n\">%s</td><td class=\"n\">%s</td><td>%s</td>"
              "<td class=\"n\">%d</td><td class=\"n\">%.1f</td></tr>"
              % (r["label"], r["rc"], count_cell(r, "pass"),
                 count_cell(r, "fail"), r["suite"],
                 r["crit"], r["elapsed_s"]))
        a("</table>")
    a("<h2>\u8bda\u5b9e\u6ce8</h2><ul>")
    a(("<li>\u5c01\u9762\u4e0a\u7684\u6bcf\u4e2a\u6570\u90fd\u89e3\u6790\u81ea\u5206\u7247\u5668\u672c\u6b21 stdout\uff0c"
       "\u6e90\u7801\u4e0d\u5e26\u8fd9\u4e9b\u6570\u5b57\u7684\u5b57\u9762\u91cf\uff1b\u6ce8\u518c\u8868\u5927\u5c0f\u53d6\u81ea\u672c\u9875\u8dd1\u7684 "
       "%d \u65cf\u5404\u81ea\u6253\u5370\u7684 <code>SHARD scope=</code> \u884c\uff0c\u4e92\u4e0d\u4e00\u81f4\u5373\u62d2\u6e32\u67d3\u3002</li>")
      % len(p["families"]))
    a("<li>\u300c\u8ddd\u590d\u6d4b\u300d\u5217\u4e0e\u9996\u5c4f\u6700\u65e7\u65cf\u540c\u6e90\uff1a"
      "\u90fd\u7531 <code>live.rounds</code> \u7ecf\u8f7d\u4f53\u65e5\u5fd7\uff08"
      "<code>state.json</code> \u4e0e\u6708\u5f52\u6863\u7684 <code>YYYY-MM-DD R####</code> "
      "\u884c\uff09\u6d3e\u751f\uff0c\u968f\u7740\u6811\u8001\u53bb\u800c\u8870\u51cf\uff1b"
      "\u65e0 live \u8bb0\u5f55\u7684\u884c\u6253\u7834\u6298\u53f7\uff0c"
      "\u65e5\u5fd7\u65e0\u6cd5\u5b9a\u65e5\u7684\u884c\u6253\u95ee\u53f7\u3002</li>")
    a("<li>\u300c\u81ea\u590d\u6d4b\u540e\u63d0\u4ea4\u300d\u5217=\u8be5\u65cf\u4e0a\u6b21\u590d\u6d4b\u65e5<b>\u4e4b\u540e</b>"
      "\u89e6\u78b0\u5b83<b>\u9759\u6001\u8bfb\u96c6</b>\u7684\u63d0\u4ea4\u6570\uff08\u8bfb\u96c6=<code>suite_reads()</code>\uff1a"
      "\u5957\u4ef6\u6587\u4ef6\u672c\u8eab + \u5b83 import \u7684\u672c\u4ed3\u6a21\u5757\u3001"
      "<b>\u5305\u62ec\u8fd9\u4e9b\u6a21\u5757\u518d import \u7684\uff08\u4f20\u9012\u95ed\u5305\u76f4\u5230\u4e0d\u518d\u589e\u957f\uff09</b>"
      "+ \u6e90\u7801\u91cc\u51fa\u73b0\u7684\u672c\u4ed3\u8def\u5f84\u5b57\u9762\u91cf\uff1b"
      "git \u6309\u65e5\u671f\u4e0e\u6587\u4ef6\u540d\u6d3e\u751f\uff0c\u4e0d\u662f\u624b\u5199\uff09\uff1b"
      "\u5355\u5143\u683c\u5c3e\u90e8\u7684\u300c\u00b7N \u6587\u4ef6\u300d\u662f\u8fd9\u4e2a\u5e76\u96c6\u7684\u5927\u5c0f\uff0c"
      "\u4e00\u4e2a\u5b57\u6807\u4e5f\u662f\u4ece\u8fd9\u4e9b\u6587\u4ef6\u4e0a\u770b\u6765\u7684\uff1b"
      "\u8fd0\u884c\u671f\u624d\u62fc\u51fa\u7684\u8def\u5f84\u4ecd\u4e0d\u5728\u8bfb\u96c6\u5185\uff0c\u6240\u4ee5\u8fd9\u4e2a\u6570\u4ecd\u662f\u4e0b\u9650\u3002"
      "\u5176\u4e2d %d \u4e2a\u5957\u4ef6\u5728\u6ce8\u518c\u8868\u91cc\u6ca1\u6709\u8bfb\u96c6\uff0c"
      "\u4e0d\u8ba1\u5165\u4efb\u4f55\u65cf\u7684\u63d0\u4ea4\u6570\u3002</li>"
      % sum(f.get("drift_unmapped", 0) for f in p["families"]))
    a("<li>\u8017\u65f6\u9010\u6b21\u4e0d\u540c\uff0c\u6240\u4ee5 <code>--check</code> \u4e0d\u91cd\u8dd1\u5957\u4ef6\uff1b\u5b83\u590d\u7b97\u7684\u662f"
      "json \u9010\u5b57\u8282\u91cd\u5e8f\u5217\u5316\u3001html \u9010\u5b57\u8282\u91cd\u6e32\u67d3\u3001\u5404\u65cf\u5224\u636e\u6570\u4e0e\u6ce8\u518c\u8868\u91cd\u65b0\u9009\u62e9\u76f8\u7b49\u3001"
      "\u6c47\u603b\u7b97\u672f\u81ea\u6d3d\u3001verdict=\u5404\u65cf rc \u6700\u5927\u503c\u6620\u5c04\u3002</li>")
    a("<li>\u300c\u672a\u6bd4\u8f83\u300d\u53d6\u81ea\u6bcf\u65cf\u5c3e\u884c\u81ea\u62a5\u7684 "
      "<code>crit_unchecked=</code>\uff1b\u8be5\u65cf\u5c3e\u884c\u65e9\u4e8e\u8fd9\u4e2a\u5b57\u6bb5"
      "\uff08R3081 \u4e4b\u524d\uff09\u65f6\u9875\u9762\u5199\u300c\u672a\u7533\u62a5\u300d\uff0c"
      "\u800c\u4e0d\u662f\u5b9e\u6d4b\u7684 0\u3002</li>")
    a("<li>\u672c\u9875\u4e0d\u8bc1\u660e\u672a\u88ab\u9009\u4e2d\u65cf\u7684\u72b6\u6001\uff0c\u4e5f\u4e0d\u66ff\u4ee3\u5168\u91cf\u7535\u6c60\uff1b\u672a\u8986\u76d6\u5957\u4ef6\u6570\u89c1\u9996\u5c4f\u3002</li>")
    a("</ul>")
    a("<h2>\u90bb\u5c45\u9762</h2><ul>")
    for name in LINKS:
        a("<li><a href=\"%s\">%s</a></li>" % (name, name))
    a("</ul></body></html>")
    return "\n".join(out) + "\n"


def dumps(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_atomic(path, text):
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def expected_from_registry():
    """AC-BSR4: re-select from the registry itself, not from the payload."""
    sys.path.insert(0, HERE)
    import battery_shard as bs

    rows, _base, _cap, _ov = bs.registry()
    exp = {}
    for prefix, key, _g in FAMILIES:
        picked = bs.select(rows, [prefix], 0)
        exp[key] = (len(picked), sum(int(r[2]) for r in picked))
    return len(rows), sum(int(r[2]) for r in rows), exp


def check_payload(payload, html_text, json_text, reg_suites, reg_criteria, exp):
    fails = []
    if json_text != dumps(payload):
        fails.append("E_JSON_FIXED_POINT")
    if html_text != render_html(payload):
        fails.append("E_HTML_FIXED_POINT")
    if (payload["registry"]["suites"], payload["registry"]["criteria"]) != (
            reg_suites, reg_criteria):
        fails.append("E_REGISTRY_DRIFT")
    for fam in payload["families"]:
        want = exp.get(fam["key"])
        if want is None:
            fails.append("E_FAMILY_UNKNOWN:%s" % fam["key"])
        elif (fam["selected"], fam["selected_criteria"]) != want:
            fails.append("E_REGISTRY_DRIFT:%s" % fam["key"])
    t = payload["totals"]
    # AC-BSR7: the family SET must be self-consistent, or totals double-count.
    want_keys = [k for _p, k, _g in FAMILIES]
    if len(set(want_keys)) != len(want_keys):
        fails.append("E_FAMILY_KEY_DUP")
    for i, (pi, _k, _g) in enumerate(FAMILIES):
        for j, (pj, _k2, _g2) in enumerate(FAMILIES):
            if i != j and pj.startswith(pi):
                fails.append("E_FAMILY_PREFIX_OVERLAP:%s:%s" % (pi, pj))
    if [f["key"] for f in payload["families"]] != want_keys:
        fails.append("E_FAMILY_SET")
    # AC-BSR8: every count on the page is arithmetic over the payload.
    if "\u4e09\u65cf" in html_text:
        fails.append("E_TYPED_FAMILY_COUNT")
    if ("%d \u65cf" % len(payload["families"])) not in html_text:
        fails.append("E_FAMILY_COUNT_ABSENT")
    if t["selected"] != sum(f["selected"] for f in payload["families"]):
        fails.append("E_TOTALS_SELECTED")
    if t["selected_criteria"] != sum(f["selected_criteria"]
                                     for f in payload["families"]):
        fails.append("E_TOTALS_CRITERIA")
    if t["families"] != len(payload["families"]):
        fails.append("E_TOTALS_FAMILIES")
    if t["uncovered_suites"] != reg_suites - t["selected"]:
        fails.append("E_TOTALS_UNCOVERED")
    want_cover = (round(100.0 * t["selected"] / reg_suites, 1)
                  if reg_suites else 0.0)
    if abs(float(t["cover_pct"]) - want_cover) > 1e-9:
        fails.append("E_TOTALS_COVER")
    reds = [f for f in payload["families"]
            if f["rc"] != 0 or f["parse"] != "ok"]
    want_verdict = "PASS" if not reds else "RED"
    if payload["verdict"] != want_verdict:
        fails.append("E_VERDICT")
    if t["red_families"] != len(reds):
        fails.append("E_TOTALS_RED")
    # AC-BSRB11 (R3082): the unchecked face is arithmetic over the payload, and
    # the page prints that same single source -- never a literal left behind by
    # an older round.
    if t.get("crit_unchecked") != sum(f.get("crit_unchecked", 0)
                                      for f in payload["families"]):
        fails.append("E_TOTALS_UNCHECKED")
    if t.get("crit_unchecked_seen") != sum(f.get("crit_unchecked_seen", 0)
                                           for f in payload["families"]):
        fails.append("E_TOTALS_UNCHECKED_SEEN")
    # AC-FULL2/AC-FULL3 (R3712): the "every family re-run against this tree"
    # claim is graded in BOTH directions and from the rows, never from the
    # sentence. A page that owns a live record for every row MUST wear the
    # marker with the same two counts this gate derives (AC-FULL2); a page with
    # even one row still carrying its landing-time reading must NOT wear it
    # (AC-FULL3), so the stronger fact can neither be faked nor hidden.
    st_live = live_state(payload)
    m_full = re.search(r'id="live-full" data-live="(\d+)" '
                       r'data-total="(\d+)"', html_text)
    if st_live["full"]:
        if m_full is None:
            fails.append("E_LIVE_CLAIM")
        elif (int(m_full.group(1)), int(m_full.group(2))) != (
                st_live["n_live"], st_live["n_total"]):
            fails.append("E_LIVE_CLAIM_COUNT")
    elif m_full is not None:
        fails.append("E_LIVE_OVERCLAIM")
    # AC-FULL4/AC-FULL5 (R3716): the freshness count is graded in both
    # directions too. A row may not be counted as recent when the carrier's log
    # dates it older than the horizon, and a row the log cannot date at all may
    # not be quietly dropped from the sentence -- an undatable reading is a debt
    # the reader must see, not a number that simply disappears from the total.
    m_fresh = re.search(r'id="live-fresh" data-recent="(\d+)" '
                        r'data-total="(\d+)" data-asof="([^"]*)" '
                        r'data-fresh-days="(\d+)" data-oldest="(-?\d+)" '
                        r'data-oldest-key="([^"]*)" data-drift-top="(-?\d+)" '
                        r'data-drift-top-key="([^"]*)" data-reads-top="(-?\d+)" '
                        r'data-reads-top-key="([^"]*)"', html_text)
    if st_live["n_live"]:
        if m_fresh is None:
            fails.append("E_LIVE_FRESH")
        else:
            if (int(m_fresh.group(1)), int(m_fresh.group(2)),
                    m_fresh.group(3), int(m_fresh.group(4))) != (
                    st_live["n_recent"], st_live["n_live"], st_live["asof"],
                    st_live["fresh_days"]):
                fails.append("E_LIVE_FRESH_COUNT")
            # AC-FULL6 (R3717): the total says how many readings are recent;
            # the reader needs to know WHICH reading goes stale first, so the
            # oldest row and its age are graded here and the per-row column is
            # graded below. Both come from live_state(), so a page that names a
            # different row, or a row whose printed age differs from the
            # derivation, is refused rather than merely looking odd.
            want_oldest = (st_live["oldest_days"] if st_live["oldest_days"]
                           is not None else -1)
            want_key = st_live["oldest"]["key"] if st_live["oldest"] else ""
            if (int(m_fresh.group(5)), m_fresh.group(6)) != (want_oldest,
                                                             want_key):
                fails.append("E_LIVE_OLDEST")
            if "\u8ddd\u590d\u6d4b" not in html_text:
                fails.append("E_LIVE_AGE_HEADER")
            for fam in payload["families"]:
                if age_cell(fam, st_live) not in html_text:
                    fails.append("%s:%s" % (
                        "E_LIVE_AGE" if fam.get("live")
                        else "E_LIVE_AGE_PHANTOM", fam["key"]))
            for f in st_live["undated"]:
                if "<code>%s</code>" % f["key"] not in html_text:
                    fails.append("E_LIVE_UNDATED:%s" % f["key"])
            # AC-FULL7/AC-FULL8 (R3718): the drift column and the named
            # next-to-re-measure row are graded from the stored reading, so a
            # page cannot print a number the rows do not carry. The unmapped
            # count is re-derived from the matrix itself (no git needed), so a
            # family cannot quietly drop labels it cannot map.
            st_drift = drift_state(payload)
            reads = suite_reads()
            if st_drift["n_scored"] != st_live["n_live"]:
                fails.append("E_LIVE_DRIFT_ABSENT")
            for fam in payload["families"]:
                if drift_cell(fam, st_drift) not in html_text:
                    fails.append("E_LIVE_DRIFT:%s" % fam["key"])
                want_unmapped = sum(1 for lbl in fam.get("suites") or []
                                    if lbl["label"] not in reads)
                if fam.get("live") and fam.get("drift_unmapped", 0) != want_unmapped:
                    fails.append("E_LIVE_DRIFT_UNMAPPED:%s" % fam["key"])
            want_tc = (st_drift["top_count"] if st_drift["top_count"]
                       is not None else -1)
            want_tkey = st_drift["top"]["key"] if st_drift["top"] else ""
            if (int(m_fresh.group(7)), m_fresh.group(8)) != (want_tc,
                                                             want_tkey):
                fails.append("E_LIVE_DRIFT_TOP")
            # AC-FULL9 (R3719): the drift count is only as wide as the read
            # set it was measured over, so the width is graded too. The stored
            # size must equal the closure derived here from suite_reads(); a
            # family with nothing mapped must print the question mark rather
            # than a zero; and the named next-to-re-measure row must carry its
            # own width in the block so the sentence cannot drift from it.
            for fam in payload["families"]:
                if not fam.get("live"):
                    continue
                want_set = set()
                for lbl in fam.get("suites") or []:
                    got = reads.get(lbl["label"])
                    if got:
                        want_set |= got
                if fam.get("reads", 0) != len(want_set):
                    fails.append("E_READS_COUNT:%s" % fam["key"])
                if not want_set and "?" not in drift_cell(fam, st_drift):
                    fails.append("E_READS_PHANTOM:%s" % fam["key"])
            want_rt = (st_drift["reads_top"]
                       if st_drift["reads_top"] is not None else -1)
            if (int(m_fresh.group(9)), m_fresh.group(10)) != (want_rt,
                                                              want_tkey):
                fails.append("E_READS_TOP")
    elif m_fresh is not None:
        fails.append("E_LIVE_FRESH_OVERCLAIM")
    if ("\u672a\u6bd4\u8f83\u5224\u636e %d" % t.get("crit_unchecked", 0)) \
            not in html_text:
        fails.append("E_PAGE_UNCHECKED")
    for fam in payload["families"]:
        if ("<td class=\"n\">%s</td>" % unchecked_cell(fam)) not in html_text:
            fails.append("E_PAGE_UNCHECKED:%s" % fam["key"])
    if "http://" in html_text or "https://" in html_text:
        fails.append("E_HTTP_LITERAL")
    for name in LINKS:
        if not os.path.isfile(os.path.join(PREVIEW, name)):
            fails.append("E_LINK_TARGET:%s" % name)
    if "\u5206\u7247\uff0c\u4e0d\u662f\u5168\u91cf\u7535\u6c60" not in payload.get("not_the_battery", ""):
        fails.append("E_SCOPE_NOTE")
    return fails


def do_check():
    stats = {}
    for path in (OUT_HTML, OUT_JSON):
        stats[path] = (os.path.getsize(path), os.path.getmtime(path))
    html_text = io.open(OUT_HTML, encoding="utf-8").read()
    json_text = io.open(OUT_JSON, encoding="utf-8").read()
    try:
        payload = json.loads(json_text)
    except ValueError as exc:
        print("BSR-CHECK RED E_JSON_UNDECODABLE reason=%s" % exc)
        return 2
    # AC-RL4 (R3667, moved to the birth site at R3668): the snapshot age is
    # printed, never hidden - and it describes the PAIR, not the verdict, so it
    # is emitted before the judgement: a check that refuses on registry drift
    # still names the round it measured in and how far the tick has moved.
    print("BSR-CHECK round=%s tick=%s snapshot_lag=%s"
          % (payload.get("round"), live_round(),
             "yes" if payload.get("round") != live_round() else "no"))
    reg_suites, reg_criteria, exp = expected_from_registry()
    fails = check_payload(payload, html_text, json_text, reg_suites,
                          reg_criteria, exp)
    after = {}
    for path in (OUT_HTML, OUT_JSON):
        after[path] = (os.path.getsize(path), os.path.getmtime(path))
    if stats != after:
        fails.append("E_WROTE_DURING_CHECK")
    if fails:
        print("BSR-CHECK RED %s" % ",".join(fails))
        return 2
    # R3354: the check line announces the pair's bytes in the shape the
    # deliverable index reads from a producer (`html=NNNB`), so a row that
    # quotes this pair is verifiable by running the command it prints.
    # R3712: two judgements joined this gate (AC-FULL2/AC-FULL3), so the
    # announced count is 10 rather than the 8 printed for ~900 rounds.
    # R3716: the freshness arm joins as two more judgements (AC-FULL4/AC-FULL5).
    # R3717: the per-row age column and the named oldest row join as one more
    # (AC-FULL6), so the count is 13 and every rise is named here rather than
    # left for a reader to diff.
    # R3719: the read-set width joins as one more (AC-FULL9), so the count is 14.
    print("BSR-CHECK name=battery-shard-report checks=14 html=%dB json=%dB "
          "bytes_html=%d bytes_json=%d verdict=%s read_only=True"
          % (stats[OUT_HTML][0], stats[OUT_JSON][0],
             stats[OUT_HTML][0], stats[OUT_JSON][0], payload["verdict"]))
    # AC-RL4 (R3667): the snapshot line above already reported round, tick and
    # lag before the verdict, so a refusing check names the same truth.
    print("BSR-CHECK VERDICT PASS")
    return 0


def do_control():
    """AC-BSR6: the gate must redden on a tampered private copy."""
    json_text = io.open(OUT_JSON, encoding="utf-8").read()
    payload = json.loads(json_text)
    bad = copy.deepcopy(payload)
    fam = bad["families"][0]
    fam["selected_criteria"] = fam["selected_criteria"] + 7
    bad_text = dumps(bad)
    bad_html = render_html(bad)
    reg_suites, reg_criteria, exp = expected_from_registry()
    fails = check_payload(bad, bad_html, bad_text, reg_suites, reg_criteria, exp)
    named = [f for f in fails if f.startswith("E_REGISTRY_DRIFT")]
    if not fails:
        print("BSR-CONTROL SUMMARY VACUOUS the gate could not see a tampered "
              "criteria count")
        return 2
    if not named:
        print("BSR-CONTROL SUMMARY MISFILED fails=%s" % ",".join(fails))
        return 2
    print("BSR-CONTROL tampered=%s field=selected_criteria delta=+7 "
          "named=%s" % (fam["key"], ",".join(fails)))
    print("BSR-CONTROL VERDICT CONFIRMED")
    return 0


def split_flag_value(args, flag):
    """AC-RL1/AC-RL2 (R3667): one flag, one value, and the value is a round.

    Measured at R3666: the landed pair named R3665 under a tick of 3666,
    because `live_round()` reads the tick at render time and the heavy pass had
    started in the window before the append that closed its own round. The
    label is a derived field, so it is repaired by the same writer that wrote
    it - never by a hand edit of the landed json. Returns (value, rest, note);
    a missing, malformed or doubled value is a named refusal.
    """
    rest = []
    value = None
    bad = "E_BSR_%s_ARG" % flag.strip("-").upper()
    i = 0
    while i < len(args):
        if args[i] == flag:
            if i + 1 >= len(args) or not re.match(r"^R\d+$", args[i + 1] or ""):
                return None, None, bad
            if value is not None:
                return None, None, bad + "_DUP"
            value = args[i + 1]
            i += 2
            continue
        rest.append(args[i])
        i += 1
    return value, rest, ""


def do_relabel(label):
    """AC-RL2/AC-RL3 (R3667): re-render the landed pair under the round it
    measured in, judged by the SAME gate that grades a fresh landing.

    The pair is read, only its `round` field moves, and the result must pass
    `check_payload` - the json fixed point, the html fixed point, the registry
    drift, every family pair, every total and every link - BEFORE either file
    is touched. A refusal writes nothing, so a mislabelled page is never
    replaced by a page that fails its own gate.
    """
    try:
        json_text = io.open(OUT_JSON, encoding="utf-8").read()
        payload = json.loads(json_text)
    except (OSError, ValueError) as exc:
        print("E_BSR_RELABEL_READ %s: %s" % (type(exc).__name__, exc))
        return 2
    before = payload.get("round")
    payload["round"] = label
    text = dumps(payload)
    page_html = render_html(payload)
    reg_suites, reg_criteria, exp = expected_from_registry()
    fails = check_payload(payload, page_html, text, reg_suites, reg_criteria,
                          exp)
    if fails:
        print("E_BSR_RELABEL_CHECK %s" % ",".join(fails))
        return 2
    write_atomic(OUT_JSON, text)
    write_atomic(OUT_HTML, page_html)
    print("BSR relabel from=%s to=%s json=%dB html=%dB same=%s"
          % (before, label, len(text.encode("utf-8")),
             len(page_html.encode("utf-8")), before == label))
    return 0


def do_drift(round_label=None):
    """AC-FULL7 (R3718): re-measure the git-derived column, run no family.

    The drift reading is the only number on the page that comes from the
    repository rather than from a suite run, so it needs its own entry point:
    it is re-measured here and the pair is re-landed through the SAME gate a
    fresh landing faces, writing nothing when the gate refuses.
    """
    try:
        json_text = io.open(OUT_JSON, encoding="utf-8").read()
        payload = json.loads(json_text)
    except (OSError, ValueError) as exc:
        print("E_BSR_DRIFT_READ %s: %s" % (type(exc).__name__, exc))
        return 2
    got = annotate_drift(payload)
    payload = build_payload(payload["families"],
                            round_label or payload.get("round"))
    text = dumps(payload)
    page_html = render_html(payload)
    reg_suites, reg_criteria, exp = expected_from_registry()
    fails = check_payload(payload, page_html, text, reg_suites, reg_criteria,
                          exp)
    if fails:
        print("E_BSR_DRIFT_CHECK %s" % ",".join(fails))
        return 2
    write_atomic(OUT_JSON, text)
    write_atomic(OUT_HTML, page_html)
    st = drift_state(payload)
    print("BSR-DRIFT since=%s commits=%d scored=%d top=%s/%s json=%dB html=%dB"
          % (got["since"], got["n_commits"], st["n_scored"],
             st["top"]["key"] if st["top"] else "-",
             st["top_count"] if st["top_count"] is not None else -1,
             len(text.encode("utf-8")), len(page_html.encode("utf-8"))))
    return 0


USAGE = (
    "usage: battery_shard_report.py [--round R#### | --relabel R####]\n"
    "       [--drift [--round R####]]\n"
    "       [--check | --control | --help]\n"
    "       (no flag)  re-derive the CEO face, measure the six shard\n"
    "                  families, write preview/battery-shard-report.json +\n"
    "                  .html, then re-derive the CEO face again\n"
    "  --round R####   pin the page round instead of reading the state tick\n"
    "  --relabel R#### re-render the landed pair under that round, judged by\n"
    "                  the same gate, writing nothing if the gate refuses\n"
    "  --drift    re-measure the per-family commits-since-recheck column from\n"
    "             git and re-land through the same gate; measures no family\n"
    "  --check    re-read the landed pair against the live registry, write nothing\n"
    "  --control  prove the checker still refuses a mutated pair, write nothing\n"
    "  --help     print this text and exit 0\n")

# R3636 AC-BSRU1: main() used to treat every argument it did not recognise as
# the measure-and-write rollout, so a typo (or --help) silently launched the
# whole battery: measured at R3636, --help and --chek each called measure()
# once and one real window lost five minutes to it before being cancelled.
# The flag set is therefore closed, and an unknown flag is refused here,
# before any family runs.
KNOWN_FLAGS = ("--check", "--control", "--help", "-h", "--round",
               "--relabel", "--drift")


def main(argv):
    args = list(argv[1:])
    try:
        # AC-RL1/AC-RL2 (R3667): the two value flags are split off BEFORE the
        # unknown-flag guard, so a `--round` with no value is a named refusal
        # instead of falling through to the rollout.
        round_label, args, note = split_flag_value(args, "--round")
        if note:
            print("BSR-REFUSED %s" % note)
            print(USAGE.rstrip("\n"))
            return 2
        relabel, args, note = split_flag_value(args, "--relabel")
        if note:
            print("BSR-REFUSED %s" % note)
            print(USAGE.rstrip("\n"))
            return 2
        unknown = [a for a in args if a not in KNOWN_FLAGS]
        if unknown:
            print("BSR-REFUSED E_BSR_ARGS unknown=%s" % ",".join(unknown))
            print(USAGE.rstrip("\n"))
            return 2
        if relabel and (round_label or args):
            print("BSR-REFUSED E_BSR_RELABEL_COMBO")
            print(USAGE.rstrip("\n"))
            return 2
        if round_label and any(a in args for a in
                               ("--check", "--control", "--help", "-h")):
            print("BSR-REFUSED E_BSR_ROUND_COMBO")
            print(USAGE.rstrip("\n"))
            return 2
        if relabel:
            return do_relabel(relabel)
        if "--help" in args or "-h" in args:
            print(USAGE.rstrip("\n"))
            return 0
        if "--check" in args:
            return do_check()
        if "--control" in args:
            return do_control()
        if "--drift" in args:
            return do_drift(round_label)
        # AC-BSRW1/AC-BSRW2 (R3651): the face the families grade must be the
        # face of THIS tree. Measured at R3650: two families that grade
        # docs/status-export.json read the PREVIOUS round's face, because the
        # only re-derivation sat after the write, so a whole pass landed a page
        # whose own families were decided against a stale face (the 44730B
        # 6c9eb527 face reproduced 5/6 rc=1 and pass 16 fail 3 rc=2 exactly).
        # The pre-apply therefore runs BEFORE any family. Its refusal is named
        # and cheap: a face that cannot be re-derived is news at the second
        # tier, not after 500s of child processes.
        face_ok, face_note, face = refresh_export_face()
        if not face_ok:
            print("E_BSR_FACE_PRE_REFUSED %s" % face_note)
            return 2
        print("BSR face pre=WRITTEN stamp=%s latest=%s bytes=%s"
              % (face.get("stamp"), face.get("latest"), face.get("bytes")))
        # AC-BSEO1/AC-BSEO2 (R3662): the export pre-apply above makes the two
        # pages derived from that face stale, so they are re-rendered HERE -
        # after the face, before the first family. Their refusal is named and
        # costs zero families, the same bargain the pre-apply itself strikes.
        entry_ok, entry_note, _entry = refresh_entry_pages()
        if not entry_ok:
            print("E_BSR_ENTRY_PRE_REFUSED %s" % entry_note)
            return 2
        print("BSR entry pages pre=RENDERED %s"
              % ",".join(name for name, _s, _a in ENTRY_WRITERS))
        # AC-BSM1/AC-BSM2 (R3668): the registry can move in the very tree this
        # pass grades, and the matrix document quotes it - so it is regenerated
        # here, after the entry pages and before the first family, with the
        # reconciler's own --check left as the only judge.
        matrix_ok, matrix_note, _matrix = refresh_matrix_doc()
        if not matrix_ok:
            print("E_BSR_MATRIX_PRE_REFUSED %s" % matrix_note)
            return 2
        print("BSR matrix pre=WRITTEN src/os/suite_matrix_reconcile.py")
        if round_label:
            print("BSR round pinned=%s tick=%s" % (round_label, live_round()))
        payload = measure(round_label)
        html_text = render_html(payload)
        write_atomic(OUT_JSON, dumps(payload))
        write_atomic(OUT_HTML, html_text)
        print("BSR landed json=%dB html=%dB verdict=%s families=%d selected=%d "
              "criteria=%d uncovered=%d"
              % (os.path.getsize(OUT_JSON), os.path.getsize(OUT_HTML),
                 payload["verdict"], payload["totals"]["families"],
                 payload["totals"]["selected"],
                 payload["totals"]["selected_criteria"],
                 payload["totals"]["uncovered_suites"]))
        # AC-BSRB13 (R3524): a board landing that leaves the CEO face naming an
        # older skipped list is half a write, so the shipped writer runs here,
        # in this process, after both halves are on disk. AC-BSRW3 (R3651): the
        # pre-apply at the top of this branch does not replace this one - the
        # landing itself changes the skipped audit, so the face is re-derived
        # once more AFTER the pair lands.
        face_ok, face_note, face = refresh_export_face()
        if not face_ok:
            print("BSR face RED %s" % face_note)
            return 2
        print("BSR face export=WRITTEN stamp=%s latest=%s bytes=%s"
              % (face.get("stamp"), face.get("latest"), face.get("bytes")))
        return 0 if payload["verdict"] == "PASS" else 2
    except Refuse as exc:
        print(str(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
