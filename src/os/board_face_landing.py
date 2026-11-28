"""AC-BFL1 (R3525): landing a board page and re-deriving the CEO face are ONE write.

R3524 closed this birth-site gap for one producer (tools/battery_shard_report.py).
The census this round measured the same shape on the other writers of
export_round.BOARD_PAGES. A board page can never become `latest_artifact`, so
landing one changes nothing visible on the CEO face unless the writer re-derives
it: the skipped audit silently ages, and the three suites that grade it redden on
the next window that looks. R3523 paid exactly that.

This module is the one definition those writers share. It takes the root
explicitly, so a writer running against a private world derives that world's
face and never the real repo's, and the shipped writer src/os/export_round.py runs in
THIS process rather than in a scheduled child.

R3526: a NON-board producer needs it too, and for a sharper reason - landing a
page outside BOARD_PAGES can change `latest_artifact`, so the face ages with no
skipped-audit row to show it. tools/preview_pair_census.py is the first such
writer and imports this same function rather than keeping a second copy.

Refusals are named, never raised: the page pair is already on disk when this
runs, so the caller's exit code stays its own.
"""

import datetime
import os
import sys


def tree_corpus(root):
    """The gate's own corpus census, or None when this world keeps no baseline.

    R3665 measured that this helper re-derived the CEO face with no corpus=
    keyword, so the one reading the census pays for (files/bytes/readable) was
    dropped from every face a board landing republished. There is exactly ONE
    derivation: export_round.tree_corpus, which asks qa_writer_census's own
    check_against_baseline for its stats out-parameter. This name stays because
    the landing path is what most writers link; a world (or a test double) with
    no readable writer reads None instead of inventing a zero.
    """
    try:
        import export_round as ER
    except Exception:
        return None
    try:
        return ER.tree_corpus(root)
    except Exception:
        return None


def refresh_export_face(root, stamp=None):
    """Re-derive docs/status-export.json for `root`. Returns (ok, note, proof).

    `stamp` is accepted for tests and pinned replays; the default is a second
    precision local ISO-8601 stamp, the same shape export_round publishes.
    """
    src_os = os.path.join(root, "src", "os")
    if src_os not in sys.path:
        sys.path.insert(0, src_os)
    try:
        import export_round as ER
    except Exception as exc:  # a private world may carry no OS writer at all
        return (False, "E_BFL_WRITER_MISSING %s: %s"
                % (type(exc).__name__, exc), {})
    if stamp is None:
        stamp = datetime.datetime.now().astimezone().replace(
            microsecond=0).isoformat()
    try:
        ok, derived, proof = ER.write(root, stamp, corpus=tree_corpus(root))
    except Exception as exc:
        return (False, "E_BFL_FACE_REFUSED %s: %s"
                % (type(exc).__name__, exc), {})
    gate = (proof or {}).get("gate")
    if not ok or gate != "CURRENT":
        return (False, "E_BFL_FACE_UNPROVEN ok=%s queue=%s" % (ok, gate),
                proof or {})
    return True, "", {"stamp": stamp,
                      "bytes": (proof or {}).get("bytes"),
                      "latest": (derived or {}).get("latest")}
