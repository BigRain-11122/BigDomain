"""Live re-measure of one battery family, with a STREAMING driver.

Why this exists (R3710): the shipped runner (tools/battery_shard.py) prints
nothing while a suite runs, so a family whose leg is over ~250s looked
indistinguishable from a dead process and two windows lost the same 295.6s leg
to a silence guard. This driver streams the child line by line (`python -u`),
prints its own LEG tick every --every seconds carrying elapsed / quiet / line
count, and kills the child at --cap. The longest silence is recorded as a
number in the evidence rather than left as an absence.

Read-only against the page: it never writes preview/. It writes one json (the
field-by-field comparison) and one log (the raw child output) and refuses to
claim equality when no SHARD summary line was seen.

Usage:
  python tools/remeasure_stream.py --plan --match os-probe-seam-dialect-
  python tools/remeasure_stream.py --round R3711 --match <slug> --cap 1900
  python tools/remeasure_stream.py --help

The --plan branch is a dry read: it prints the landed row, its landed cost and
the shipped --dry selection count so over-selection is caught before the leg is
paid for.
"""

import io
import json
import os
import re
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, "preview", "battery-shard-report.json")
RUNNER = os.path.join(ROOT, "tools", "battery_shard.py")
FIELDS = ("selected", "selected_criteria", "green", "executed",
          "crit_mismatch")
SUMMARY = re.compile(
    r"^SHARD rc=(\d+) scope=SHARD selected=(\d+) executed=(\d+) green=(\d+) "
    r"criteria=(\d+) crit_mismatch=(\d+) elapsed=([0-9.]+)s")
DRY_SELECTED = re.compile(r"^SHARD rc=(\d+).*selected=(\d+)\s*$")


def usage():
    sys.stdout.write(__doc__.strip() + "\n")


def parse(argv):
    opts = {"match": "", "cap": 460.0, "every": 5.0, "round": "",
            "out_json": "", "out_log": "", "plan": False}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("--help", "-h"):
            usage()
            return "HELP"
        if arg == "--plan":
            opts["plan"] = True
        elif arg in ("--match", "--cap", "--every", "--round",
                     "--out-json", "--out-log"):
            if i + 1 >= len(argv):
                sys.stdout.write("REFUSED %s needs a value\n" % arg)
                return None
            value = argv[i + 1]
            i += 1
            if arg == "--match":
                opts["match"] = value
            elif arg == "--cap":
                opts["cap"] = float(value)
            elif arg == "--every":
                opts["every"] = float(value)
            elif arg == "--round":
                opts["round"] = value
            elif arg == "--out-json":
                opts["out_json"] = value
            else:
                opts["out_log"] = value
        else:
            sys.stdout.write("REFUSED unknown flag %s (try --help)\n" % arg)
            return None
        i += 1
    if not opts["match"]:
        sys.stdout.write("REFUSED --match is required (try --help)\n")
        return None
    if not opts["plan"] and not opts["round"]:
        sys.stdout.write("REFUSED --round is required unless --plan\n")
        return None
    return opts


def landed_rows():
    if not os.path.exists(PAGE):
        return []
    with io.open(PAGE, encoding="utf-8") as handle:
        return json.load(handle).get("families") or []


def landed_for(name):
    return [r for r in landed_rows() if r.get("match") == name]


def plan(name):
    rows = landed_for(name)
    if not rows:
        print("PLAN REFUSED E_NO_LANDED_ROW %s" % name)
        return 2
    row = rows[0]
    print("PLAN match=%s key=%s landed=%s cost_s=%s live=%s"
          % (name, row.get("key"),
             [row.get(k) for k in FIELDS],
             row.get("landed_cost_s") or row.get("cost_s"),
             bool(row.get("live"))))
    proc = subprocess.run(
        [sys.executable, "-u", RUNNER, "--match", name, "--dry"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    text = proc.stdout.decode("utf-8", "replace")
    hit = None
    for line in text.splitlines():
        found = DRY_SELECTED.match(line.strip())
        if found:
            hit = found
    if not hit:
        print("PLAN REFUSED E_NO_DRY_SUMMARY rc=%s" % proc.returncode)
        return 2
    dry_selected = int(hit.group(2))
    ok = proc.returncode == 0 and dry_selected == int(row.get("selected") or 0)
    print("PLAN dry_selected=%d landed_selected=%s rc=%s verdict=%s"
          % (dry_selected, row.get("selected"), proc.returncode,
             "PASS" if ok else "FAIL"))
    return 0 if ok else 2


def run_streaming(name, cap, every):
    started = time.time()
    proc = subprocess.Popen(
        [sys.executable, "-u", RUNNER, "--match", name],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = []
    marks = {"last": started, "count": 0}

    def reader():
        for raw in proc.stdout:
            text = raw.decode("utf-8", "replace").rstrip("\r\n")
            lines.append(text)
            marks["last"] = time.time()
            marks["count"] += 1
            sys.stdout.write("CHILD %s\n" % text)
            sys.stdout.flush()

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    worst = 0.0
    timed_out = False
    beat = started + every
    while thread.is_alive():
        now = time.time()
        quiet = now - marks["last"]
        worst = max(worst, quiet)
        if now - started > cap:
            timed_out = True
            proc.kill()
            break
        if now >= beat:
            sys.stdout.write("LEG tick=%4.0fs quiet=%4.0fs lines=%d\n"
                             % (now - started, quiet, marks["count"]))
            sys.stdout.flush()
            beat = now + every
        time.sleep(0.2)
    thread.join(timeout=10)
    rc = proc.wait()
    body = {"match": name, "rc": rc, "timed_out": timed_out,
            "cap_s": cap, "wall_s": round(time.time() - started, 1),
            "lines": marks["count"],
            "worst_quiet_s": round(min(worst, cap), 1),
            "raw_tail": lines[-3:], "live": None}
    hit = None
    for line in lines:
        found = SUMMARY.match(line)
        if found:
            hit = found
    if hit:
        body["live"] = {
            "rc": int(hit.group(1)),
            "selected": int(hit.group(2)),
            "executed": int(hit.group(3)),
            "green": int(hit.group(4)),
            "selected_criteria": int(hit.group(5)),
            "crit_mismatch": int(hit.group(6)),
            "elapsed_s": float(hit.group(7)),
        }
    return body, "\n".join(lines)


def write(path, text):
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def main(argv):
    opts = parse(argv)
    if opts == "HELP":
        return 0
    if opts is None:
        return 2
    if opts["plan"]:
        return plan(opts["match"])
    rows = landed_for(opts["match"])
    if not rows:
        print("REFUSED E_NO_LANDED_ROW %s" % opts["match"])
        return 2
    row = rows[0]
    print("LEG start %s landed=%s cap=%ss"
          % (opts["match"], [row.get(k) for k in FIELDS], opts["cap"]))
    sys.stdout.flush()
    body, text = run_streaming(opts["match"], opts["cap"], opts["every"])
    body["key"] = row.get("key")
    body["landed"] = {k: row.get(k) for k in FIELDS}
    live = body.get("live") or {}
    body["diffs"] = [k for k in FIELDS if live.get(k) != row.get(k)]
    body["equal"] = bool(live) and not body["diffs"]
    payload = {
        "round": opts["round"],
        "driver": "streaming heartbeat (%.0fs) with a %.0fs cap"
                  % (opts["every"], opts["cap"]),
        "families": [body],
        "picked": 1,
        "equal": 1 if body["equal"] else 0,
        "differing": 0 if body["equal"] else 1,
        "differing_names": [] if body["equal"] else [opts["match"]],
        "elapsed_s": body["wall_s"],
    }
    out_json = opts["out_json"] or os.path.join(
        ROOT, "qa", "round-%s-remeasure.json" % opts["round"])
    out_log = opts["out_log"] or os.path.join(
        ROOT, "qa", "round-%s-remeasure.log" % opts["round"])
    write(out_json, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    write(out_log, "# %s rc=%s\n%s\n" % (opts["match"], body["rc"], text))
    print("%-24s wall=%5.1fs worst_quiet=%4.1fs lines=%d live=%s landed=%s "
          "diffs=%s"
          % (opts["match"], body["wall_s"], body["worst_quiet_s"],
             body["lines"], [live.get(k) for k in FIELDS],
             [row.get(k) for k in FIELDS], body["diffs"] or "none"))
    print("REMEASURE %s picked=1 equal=%d differing=%d total_wall=%.1fs "
          "json=%s log=%s"
          % ("PASS" if body["equal"] else "RED", payload["equal"],
             payload["differing"], body["wall_s"],
             os.path.relpath(out_json, ROOT), os.path.relpath(out_log, ROOT)))
    sys.stdout.flush()
    return 0 if body["equal"] else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
