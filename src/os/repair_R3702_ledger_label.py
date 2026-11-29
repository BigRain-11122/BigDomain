"""R3702 measured label repair: the two live lines labelled R3698 are the tail
of the R3697 (census-pricing) round.

Measured at R3702 (the board head named the legislative gap first): the live
window of src/os/state.json carries five consecutive lines around ticks
3697/3698 --

    ... R3697 GROUP SCAN ...
    ... R3697 PRICED ...
    ... R3697 REMEASURED ...
    ... R3698 HONEST (tail of the census-pricing round, landed on its own
        tick because one append names one round): ...
    R3698 tokens: local=~18k api=0 api_reason=...

The HONEST line says in its own words that it is the tail of the census-pricing
round, which is R3697, and R3698 carries nothing else: no scan, no pin, no
product. The labels were an artefact of the append face anchoring one round per
tick (E_LAP_ROUND_ORPHAN refuses a ledger row that names any round other than
the one the append lands on), so the round that owns the spend was left without
a ledger line and the coverage law (AC-LGR8) read rounds_without_ledger=[3697].

Two sanctioned repairs existed and both were rejected: forging a 'R3697
tokens:' row is exactly what E_LAP_ROUND_ORPHAN exists to stop, and widening
AC-LGR8 to accept a standing declaration would leave the round permanently
unledgered. The third path is the R2522 precedent -- a mislabelled round token
is a token defect, and the repair is a prefix normalisation that drops no
sentence, count or disclosure.

This script rewrites ONLY those two round tokens: 'R3698 HONEST' -> 'R3697
HONEST' and 'R3698 tokens:' -> 'R3697 tokens:'. Every other byte is untouched
(the edit is a same-length byte replacement on the raw file, so EOL style,
indent and ordering survive). It refuses to run when the expected token set is
not present exactly once, it is idempotent (a second pass is a no-op), and
--check writes nothing.

Usage: python src/os/repair_R3702_ledger_label.py [--check] [--execute]
       [--state <path>]        (--state exists so a control can point at a
                                private world; the default is the live file)
  exit 0 = repaired, or nothing to repair (--check: dry reading only)
  exit 1 = unexpected token set, nothing written
  exit 5 = bad flags
"""

import hashlib
import io
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(BASE, "os", "state.json")

ANCHOR_HONEST = b'"2026-11-29 R3698 HONEST (tail of the census-pricing round'
ANCHOR_SPEND = (b'"R3698 tokens: local=~18k api=0 api_reason=no cloud call: '
                b"one five-still scan")
HONEST_PAIR = (b'"2026-11-29 R3698 HONEST', b'"2026-11-29 R3697 HONEST')
SPEND_PAIR = (b'"R3698 tokens:', b'"R3697 tokens:')
# Prose is allowed to mention R3698 (later rounds name this very receipt), so
# the guard counts only log items whose ROUND TOKEN is R3698, never mentions.
TOKEN_STARTS = (b'"R3698 ', b'"R3698tokens', b'"2026-11-29 R3698 ')


def read_bytes(path):
    with io.open(path, "rb") as handle:
        return handle.read()


def count(raw, needle):
    return raw.count(needle)


def token_lines(raw):
    """Log items whose round token is R3698 (a mention in prose is not a line)."""
    hits = 0
    for line in raw.splitlines():
        body = line.strip()
        for start in (b'"R3698 ', b'"R3698tokens', b'"2026-11-29 R3698 '):
            if body.startswith(start):
                hits += 1
                break
    return hits


def payload_ok(raw, log_len):
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return False, "json"
    if not isinstance(data.get("log"), list):
        return False, "log"
    if len(data["log"]) != log_len:
        return False, "log_len"
    return True, "ok"


def main(argv):
    flags = [a for a in argv if a.startswith("--")]
    bad = [a for a in flags if a not in ("--check", "--execute", "--state")]
    if bad:
        print("E_R3702_BAD_ARGS: unknown flag %s" % bad[0])
        return 5
    if "--check" in flags and "--execute" in flags:
        print("E_R3702_BAD_ARGS: --check and --execute are exclusive")
        return 5
    path = STATE
    if "--state" in flags:
        idx = argv.index("--state")
        if idx + 1 >= len(argv):
            print("E_R3702_BAD_ARGS: --state needs a path")
            return 5
        path = argv[idx + 1]
    if not os.path.exists(path):
        print("E_R3702_NO_STATE: %s" % path)
        return 1

    raw = read_bytes(path)
    before_sha = hashlib.sha256(raw).hexdigest()
    honest_n = count(raw, ANCHOR_HONEST)
    spend_n = count(raw, ANCHOR_SPEND)
    stale_n = token_lines(raw)
    base_ok, base_why = payload_ok(raw, len(json.loads(raw.decode("utf-8"))
                                            .get("log") or []))

    # Idempotent no-op: already repaired and no R3698 token left.
    if honest_n == 0 and spend_n == 0 and stale_n == 0:
        print("NOOP already repaired sha256=%s json=%s" % (before_sha,
                                                           base_why))
        return 0

    reasons = []
    if honest_n != 1:
        reasons.append("honest_anchor=%d" % honest_n)
    if spend_n != 1:
        reasons.append("spend_anchor=%d" % spend_n)
    if stale_n != honest_n + spend_n:
        reasons.append("r3698_tokens=%d" % stale_n)
    if not base_ok:
        reasons.append("payload=%s" % base_why)
    if reasons:
        print("REFUSED token set does not match this repair: %s -- nothing "
              "written sha256=%s" % (" ".join(reasons), before_sha))
        return 1

    log_len = len(json.loads(raw.decode("utf-8"))["log"])
    out = raw.replace(HONEST_PAIR[0], HONEST_PAIR[1], 1)
    out = out.replace(SPEND_PAIR[0], SPEND_PAIR[1], 1)
    if token_lines(out):
        print("REFUSED an R3698 round token survived the replacement -- "
              "nothing written")
        return 1
    ok, why = payload_ok(out, log_len)
    if not ok:
        print("REFUSED payload check failed (%s) -- nothing written" % why)
        return 1
    if len(out) != len(raw):
        print("REFUSED length moved %d -> %d -- nothing written"
              % (len(raw), len(out)))
        return 1

    after_sha = hashlib.sha256(out).hexdigest()
    if "--execute" not in flags:
        print("CHECK would repair 2 round tokens honest=%d spend=%d bytes=%d "
              "sha256=%s (dry run, nothing written)"
              % (honest_n, spend_n, len(out), before_sha))
        return 0

    with io.open(path, "wb") as handle:
        handle.write(out)
    check = read_bytes(path)
    print("REPAIRED round_tokens=2 bytes=%d log_lines=%d sha256=%s -> %s"
          % (len(check), log_len, before_sha, hashlib.sha256(check).hexdigest()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
