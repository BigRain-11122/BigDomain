"""Product health-check runner (BigDomain explore-line item #9, R594;
pay/member standalone-reconcile extension, R595 follow-up row;
five-suite fan-out expansion, R1063 - benchgate/citymodel/compliance/
minors wiring, closing the drift between this runner's fan-out and the
shipped modules).

One command = the full sandbox regression fan-out (thirty-nine
acceptance suites, 420 pre-registered criteria in total) plus the
standalone reconcile product face for all three bookkeeping domains,
each with a clean/tamper dual control:

  ledger  demo built via the ledger public API  -> reconcile exit 0,
          tampered copy (materialized balance +1) -> exit 2
  pay     demo built via the pay public API (orders + mock-callback
          grant chain + ledger conversion bridge) -> reconcile exit 0,
          tampered copy (granted order amount_cent +1) -> exit 2
  member  demo built via the member public API (activate / consume /
          refund / voucher lifecycle on a real pay grant) ->
          reconcile exit 0, tampered copy (one credits audit row
          deleted) -> exit 2

Live-db passthrough evaluation (R595 AC-RA10, honest conclusion): all
three reconcile CLIs already accept external database paths (ledger
and pay via positional argv, member via argparse flags); the demo dual
controls below run them against throwaway tmp-dir databases, which is
the passthrough proof - production bootstrap passes real db paths
through the same arguments, no new CLI surface is needed now.

Suite scenario logic stays inside each acceptance suite - this
runner orchestrates, it does not duplicate (no-reinvent-wheel law).
Pre-registered criteria: AC-RA1..RA5 = src/os/backlog.md R594 row;
AC-RA6..RA10 = src/os/backlog.md R595 row.

Usage:
    python reconcile_all.py [evidence_log_path]
(the optional path makes this runner tee its own utf-8 evidence log
while still streaming to the console; pass e.g.
qa/reconcile-all-R595.log)

Interpreter: run under the full-assembly python (the system install
carrying cv2, cryptography, blind_watermark, numpy and websockets).
The lobby suite's minimal .venv (pip + websockets only) is a
single-suite assembly: it lacks the watermark / pay-v3-real
dependencies, and on this machine it is denied writes to the system
temp dir so tempfile.gettempdir() falls back to CWD (R684 triage
verdict; qa/runner-triage-R684.log).
"""

import collections
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

BASE = os.path.dirname(os.path.abspath(__file__))

# R2479 AC-RSC1: ONE named per-suite cap for the whole battery. The headroom
# reader in src/os/runner_suite_timeout_cap.py reads THIS line rather than
# carrying a second literal, so the instrument cannot drift from the run it
# describes. The flat 300 that lived here had no headroom left: three ledger
# suites measured 232.2s / 268.1s / 300.1s and the third one lost the cap
# inside a loaded battery (R2393 leg 3, R2466 leg 2, R2478 leg 1).
SUITE_TIMEOUT_S = 600

# R2479 AC-RSC2: declared per-suite overrides, keyed by the suite label that
# appears in the registry and in every evidence line. The mechanism exists so
# the next slow arrival is a one-line declaration instead of a global widening
# that would hide every other suite.
#
# R2598 declaration: ledger-apimarket-refundregister measured 191.6s (R2595
# leg) then 409.6s (R2596 leg) and then lost the 600s cap inside the R2598
# battery, while the SAME suite finished in 296s when run alone on this same
# tree at 04:22-04:27 - the load artefact the headroom reader names, not a
# code defect. 900s = 1.5x the slowest measured in-battery leg.
SUITE_TIMEOUT_OVERRIDES = {
    "ledger-apimarket-refundregister": 900,
}

LEDGER = os.path.join(BASE, "ledger")
PAY = os.path.join(BASE, "pay")
MEMBER = os.path.join(BASE, "member")
LOBBY = os.path.join(BASE, "lobby")


def _wire_paths():
    """Put every product dir on sys.path (deterministic front order:
    lobby, member, pay, ledger). No module-name collisions among the
    in-process imports (store/sec_gate resolve to lobby only, catalog
    and member to member only, orders and adapters to pay only, ledger
    to ledger only); the per-domain reconcile scripts are never
    imported in-process - they run as child processes below."""
    for d in (LEDGER, PAY, MEMBER, LOBBY):
        if d not in sys.path:
            sys.path.insert(0, d)


def _load_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)

# Machine-readable CLI contract (R2362). src/os/runner_arg_guard.py IMPORTS
# this dict instead of keeping a second hand-written flag list, so the guard
# and this runner cannot drift apart. It stays beside main()'s real behaviour:
# one optional positional (evidence path), no flags of its own, and a bare
# `--help` answered as a question rather than silently becoming a file name.
CLI_CONTRACT = {
    "name": "reconcile_all.py",
    "known_flags": (),
    "max_positional": 1,
    "positional_label": "evidence_log_path",
}

SUITES = [
    # (label, suite path relative to the sandbox root, expected criteria)
    # R1773 lobby room-level message read face: per-room chat counts +
    # distinct active-actor aggregation, pure-read derivation on the
    # EventStore (zero UPDATE, standing disclaimer envelope,
    # fail-closed without a wired disclaimer) - AC-S14/S15.
    # R1790 room.board protocol wiring face - AC-S16 (18 -> 19).
    # R1791 room.board optional payload.rooms subscription filter -
    # default absent/None keeps the full board, Python-side
    # order-preserving row filter after the store read face (zero
    # second SQL engine), bad forms fail closed E_BAD_FRAME,
    # explicit [] is an honest empty interest set - AC-S17 (19 -> 20).
    # R1792 event-derived idea pool face: idea_pool_board pure-read
    # derivation over type='idea.submit' rows (restart-surviving
    # replacement for the read reliance on the in-memory
    # proposal_pool stub) + idea.board wire face with the same
    # optional rooms filter law - AC-S18/S19 (20 -> 22).
    # R1869 month-window parameter on both lobby board read faces:
    # window=None keeps the full-history read byte-stable; an
    # explicit "YYYY-MM" window slices the row set by each event's
    # own record-time month (substr(ts_utc,1,7)) before the
    # per-zone aggregation, zone order and envelope untouched; 14
    # bad-window forms reject the dedicated E_LS_BAD_WINDOW
    # fail-closed after the disclaimer gate; pure-read law,
    # determinism and the live-db manual-SQL cross kept -
    # AC-S20/S21/S22 (22 -> 25).
    # R1876 cross-month roll preservation on both lobby board
    # faces: explicit-ts data-driven roll (no frozen clock), the
    # new-month grid is born inside the November window, the
    # October window keeps the pre-roll snapshot byte-identical
    # with bidirectional non-penetration, the default read stays
    # the full-window semantics (both months merged, the two
    # windows partition it exactly) and the immutable events
    # total is kept with the cross-board non-counted rows
    # isolated - AC-S23/S24/S25 (25 -> 28).
    # R1882 read-cap limit parameter on both lobby board read
    # faces: limit=0 sole default sentinel (full read
    # byte-identical), positive int caps to the zone-ascending
    # tail window with the four-key overflow block {limit, total,
    # returned, truncated} (total = windowed full count, never
    # post-truncation), five bad forms fail-closed E_LS_BAD_LIMIT
    # before the window gate, honest-empty four keys, pure-read +
    # live-db cross - AC-S26..S31 (28 -> 34).
    # R1891 board persist example window on both lobby board read
    # faces: close + same-db reopen reproduces every read face
    # (default / cap / window x cap) byte-for-byte (derived-face
    # zero in-memory drift), post-restart new data drifts the
    # default face while old explicit windows stay frozen, a
    # second restart keeps the guarantee, pure-read law across
    # restarts - AC-S32..S38 (34 -> 41).
    # R1892 idem_seen restart semantics window on chat.send: in-TTL
    # replay absorption re-acks the original evt_id, cross-restart
    # replay re-enters the event flow (the in-memory TTL+FIFO cache
    # dies with the process - honest boundary), TTL expiry admits a
    # legitimate resend, FIFO cap eviction is honest - AC-S39..S43
    # (41 -> 46).
    # R1899 idem key binding semantics window on chat.send: the dedup
    # key binds the client id to the exact text (same id + different
    # text = fresh event with both keys coexisting), the cache is
    # server-instance scoped (cross-connection replay absorbs), id
    # and text domains are independent, and the strip/truncate
    # normalization happens before the key digest - AC-S44..S48
    # (46 -> 51).
    # R1915 room.board protocol-face persist across full server
    # process restarts (adjudication: the store-level read-face
    # persist is already in-book via R1891 AC-S32..S38; the genuine
    # zero-in-book surface is the PROTOCOL face with its
    # payload.rooms subscription filter across a ServerProc stop ->
    # same-config same-db same-port restart): pre-restart five-face
    # protocol snapshot (full / filter / empty / None-default, manual
    # SQL cross, month window SQL-derived), restarted process
    # reproduces every protocol read byte-for-byte at the payload
    # level (frame ts_utc/room stripped as envelope noise), new data
    # through the live protocol recomputes (zero cache, existing
    # config-room gate honored), a stopped-window explicit-ts
    # November row (R1876 product path) is born in the new month
    # window while the old month window stays frozen across restart
    # x new data, and a second restart keeps sequential-instance
    # byte identity; pure-read battery + sha256 double-proof hygiene
    # - AC-S49..S54 (51 -> 57).
    # R2012 idem_seen TTL/FIFO boundary window: the TTL window is
    # fixed at first processing (an absorbed replay never slides
    # it), a post-expiry resend re-arms the cache with the NEW
    # evt_id, windows stagger per-key independently, len==cap is
    # the no-eviction boundary and the cap+1-th distinct key evicts
    # the FIFO oldest (evicted-while-live re-entry) - AC-IDT1..IDT8
    # (57 -> 65).
    # R2014 (criteria pre-registered R2013) idem gate-order budget
    # window: the idempotency gate sits BEFORE the rate limit
    # (server.py "replay costs no budget"), so replays of processed
    # sends absorb as duplicates without burning, freeing or
    # extending rate budget while the 5/10s window stays saturated
    # - fresh-storm + 10-replay storm + 6th-fresh rejection + no-id
    # control anchor, all on shipped config values - AC-IDB1..IDB7
    # (65 -> 72).
    # R2042 idem_seen expired-resend billing window: a TTL-expired
    # resend of the same (id,text) is billed as a fresh unit - at
    # saturation it answers E_RATE_LIMIT instead of absorbing as a
    # duplicate, a rejected expired resend does not re-arm the
    # cache, and on a clean window it really consumes a budget slot
    # (5th-fresh exhaustion proof + re-armed free replay after the
    # billed resend; behavioral-proof method, violations below the
    # mute trigger) - AC-IDR1..IDR7 (72 -> 79).
    ("lobby", os.path.join("lobby", "test_client.py"), 79),
    # R2457: the city read face gains a page, not an endpoint - GET /city and
    # GET /city/ serve the shipped city_view.html bytes while /city/snapshot
    # and /census/<id> keep their exact JSON contract, so a visitor can end
    # up looking at the silicon city in a browser. (AC-CV1..AC-CV6 were
    # pre-registered in src/os/backlog.md at R2457 BEFORE the page and this
    # suite existed.) Both legs run the real server on private ports and a
    # temp db, and the last leg serves a city dir with no snapshot package.
    ("os-lobby-city-view", os.path.join("lobby", "test_city_view.py"), 6),
    # 19.9 entrance checkout face (R2459, P-47-4): the shipped pay_mock and
    # msgsec_stub become a page a person can click through - GET /checkout/
    # plus order/pay/send/state routes, with the entrance gate ordered BEFORE
    # the content gate. Every criterion is read off a real server on port 0.
    # (AC-CKD1..AC-CKD6 were pre-registered in src/os/backlog.md at R2459
    # BEFORE this suite and its module existed.)
    ("os-lobby-checkout-demo", os.path.join("lobby", "test_checkout_demo.py"), 6),
    # hub ledger face + measured live map (R2471): the entry page publishes the
    # token console as a fourth face and paints each face from a TCP probe made
    # during the request (AC-HLL1..AC-HLL6 pre-registered in src/os/backlog.md
    # at R2471 BEFORE this suite, its module edit and its card existed).
    ("lobby-hub-ledger", os.path.join("lobby", "test_hub_ledger_live.py"), 6),
    # hub UGC card and live wiring (R2475): the newest shipped console - the
    # UGC submit/review page on port 8098 - enters the entry payload and the
    # measured live map, so one URL reaches all five faces (AC-HUG1..AC-HUG6
    # pre-registered in src/os/backlog.md at R2475 BEFORE this suite existed).
    ("lobby-hub-ugc", os.path.join("lobby", "test_hub_ugc.py"), 6),
    # hub control-panel card (R2484): the one door finally leads to the panel,
    # so a person who opens the hub learns a click-to-start surface exists and
    # the live map reports it (AC-HPN1..AC-HPN6 pre-registered in
    # src/os/backlog.md at R2484 BEFORE this suite, the hub_page edit, the
    # hub.html card and the server.py flag existed).
    ("lobby-hub-panel", os.path.join("lobby", "test_hub_panel.py"), 6),
    # hub membership face (R2489): the 19.9 entrance's other side - what a
    # person actually holds - finally reachable from the ONE door, with its
    # live marker and a --member-port flag; the panel gains member as a fifth
    # startable face and the proof starts a REAL member page (AC-HMB1..AC-HMB6
    # pre-registered in src/os/backlog.md at R2489 BEFORE this suite, the
    # hub_page edit, the hub.html card, the server flag, the panel row and the
    # member_page default-port change existed).
    ("lobby-hub-member", os.path.join("lobby", "test_hub_member.py"), 6),
    # R2489 also wires the R2487 membership page suite itself: it shipped at
    # R2487 and its own closeout disclosed that the registry was unmoved, so
    # no battery had ever walked it (AC-MFN1..AC-MFN6 live in that suite).
    ("member-face", os.path.join("member", "test_member_page.py"), 6),
    # one-command sandbox launcher (R2477): every face the hub publishes on
    # OS-assigned ports, readiness proved by a real connect plus the hub's own
    # probe map, and a teardown that leaves no port open (AC-STL1..AC-STL6
    # pre-registered at R2477; AC-STL7..AC-STL9 pinned at R2936 BEFORE the
    # launcher grew the panel and membership faces).
    # R2979 adds AC-STL12..AC-STL13 (plan_ports.py): one plan() call hands
    # every plan key a DISTINCT port - the used-set free_port keeps is what
    # prevents a share, and R2977's mapping criterion deliberately passed a
    # fully explicit map, so the allocator itself had never been judged. The
    # live arm really binds (ten loopback sockets bound and closed at once);
    # the red control wires in allocators that ignore the used-set.
    # R2980 adds AC-STL14..AC-STL15 (plan_ports.override_coverage): the OVERRIDE
    # face of the same question - overrides enter the used-set but are never
    # compared with each other, and a key the plan does not carry is dropped in
    # silence. Criterion-first, zero run-time change.
    # R2981 adds AC-STL16..AC-STL17 (the report's override face): the collision
    # plan() already knows is published in the launcher's report, measured once
    # on the shipped path by giving two plan keys one number.
    # R2982 adds AC-STL18..AC-STL19 (the record's override face): the same
    # collision is published EARLIER, in the machine record claimed before the
    # first child exists, measured while the report does not exist yet.
    ("start-all", os.path.join("test_start_all.py"), 20),
    # kill-on-close job object (R2937): the defect R2934 MEASURED - a launcher
    # killed hard leaves its children holding sandbox ports - answered by the
    # kernel instead of by a `finally`. AC-KOC1..AC-KOC5 were pinned in
    # src/os/backlog.md BEFORE the job wiring and this suite existed.
    # R2976 adds AC-KOC9..AC-KOC10 (face_coverage): the panel-startable subset
    # AC-KOC8's result rests on is asserted, with a red control that proves
    # the assertion can say no. An anti-decay assertion, not a security
    # boundary - it consults no request path.
    # R2977 adds AC-KOC11..AC-KOC12: the port keys behind those faces are
    # DISTINCT, because a shared key satisfies "a socket per face" while
    # plan() hands both faces one port and the second start fails E_NOT_UP.
    ("kill-on-close", os.path.join("test_kill_on_close.py"), 12),
    # machine-wide launcher record (R2939): the ownership declaration R2938
    # shipped was ARGV - it travelled from the launcher to its own child and
    # nowhere else - so a second door on the same machine forked the sandbox
    # with no refusal anywhere. src/sandbox/launcher_registry.py claims one
    # per-user record exclusively and a second launcher re-measures it (pid
    # alive AND the recorded hub really answers) before refusing by name, with
    # zero children started. AC-LND1..AC-LND5 were pinned in src/os/backlog.md
    # BEFORE this suite and the leaf module existed. AC-LND6..AC-LND7 (R2974)
    # were pinned in the R2974 backlog PIN row BEFORE the pid_started wiring:
    # the record now names a PROCESS (pid + its creation stamp) instead of a
    # pid, so a number the system recycled cannot resurrect a dead holder.
    # R2978 adds AC-LND8..AC-LND9 (record_writers.py): the stamp only protects
    # anything if the WRITERS publish it, so every shipped call site that can
    # write the record is judged statically - a third writer that omits the
    # field, or one that strips it, is refused by file and line, while test
    # fixtures are published as COUNTED exemptions and the reader keeps
    # judging an older stampless record the way R2974 left it.
    ("launcher-registry", os.path.join("test_launcher_registry.py"), 9),
    # R2940: the record above is a FILE and a file can be deleted, so the gate
    # moved to a KERNEL NAMED MUTEX whose existence IS the holder and which the
    # kernel drops when the holder dies. AC-LMX1..AC-LMX5 were pinned in
    # src/os/backlog.md BEFORE this suite and the leaf module existed.
    ("launcher-mutex", os.path.join("test_launcher_mutex.py"), 5),
    # R2941: the gate above guards the LAUNCHER, so a face started by hand
    # beside a serving launcher was never refused (measured at R2940). The
    # birth-site check now lives in the shipped face entries: a face asks the
    # kernel claim whether its own parent is the holder before it binds.
    # AC-HSG1..AC-HSG5 were pinned in src/os/backlog.md BEFORE this suite,
    # src/sandbox/birth_gate.py and the six entry wires existed; AC-HSG6..8
    # (R2942) moved the gate into the nine shipped starters.
    ("birth-gate", os.path.join("test_birth_gate.py"), 11),
    # R2943: birth_gate judges every face that is started through a shipped
    # starter, so a script that builds a server class ITSELF was outside the
    # range with nothing bounding it (R2942 disclosure). src/sandbox/
    # bind_site_scan.py is that bound: a static AST read that refuses a new
    # raw server construction by name, refuses a server subclass in a module
    # that never calls checked_server, refuses a websockets serve() in a module
    # that never calls birth_gate.guard(), and refuses a .bind() site that is
    # not declared in bind_sites.json. AC-BSC1..AC-BSC5 were pinned in
    # src/os/backlog.md BEFORE the scanner, the baseline and this suite existed.
    # R2944 added the fifth kind: an asyncio server call (asyncio.start_server,
    # <loop>.create_server, or bare start_server after a from-asyncio import)
    # must have birth_gate.guard() in the SAME function body, because an
    # asyncio server binds when the coroutine is awaited and checked_server
    # only wraps synchronous factories. AC-BSC6..AC-BSC7 pinned in
    # src/os/backlog.md BEFORE this row and the rule. R2945 added AC-BSC8..9:
    # which guard CALL counts is now judged (statement level in the same body,
    # strictly before the site line), so a guard after the await or one nested
    # in a branch no longer passes.
    # R2946: the ws-serve kind moved onto the same judgement as the asyncio
    # kind (statement level, same body, strictly before the site line), so a
    # guard after serve(), in another function, or in a branch no longer
    # passes, and the shipped lobby is judged at its own bind site.
    # R2969: the unix half of the asyncio family joined the same kind and the
    # same rule (asyncio.start_unix_server / <loop>.create_unix_server / the
    # bare name when imported from asyncio), so those sites are no longer
    # silent; AC-BSC13..AC-BSC14 pin the shape and the pinned-revision red
    # control.
    # R2970: the socketserver construction family (module alias, from-name,
    # alias chain, socketserver-based subclasses) is judged at the construction
    # site with the http-server rule; AC-BSC15..AC-BSC17 pin it, prove the
    # live tree lists the same rows before and after, and measure why
    # serve_forever itself is not a bind site. R2971 follows a server class
    # another repo module re-exports, and AC-BSC18..AC-BSC20 pin that plus the
    # measured range of the two shapes still unnamed. R2972 keys the export map
    # by the DOTTED module path as well as the stem, and AC-BSC21..AC-BSC22 pin
    # that plus the measured declaration that a bare dotted import leaves the
    # three-part attribute chain out of range. R2973 JUDGES that chain when the
    # module's own bare `import a.b` licenses its exact spelling, and AC-BSC23..
    # AC-BSC24 pin that plus the measured declaration that no live call uses it.
    ("bind-site-scan", os.path.join("test_bind_site_scan.py"), 27),
    # sandbox control panel (R2481): the other half of what R2477 disclosed as
    # unmet - a browser can now START a face, because POST /panel/api/start
    # really spawns the shipped module on an OS-assigned port and reports the
    # URL only after that socket accepts (AC-PAN1..AC-PAN6 pre-registered in
    # src/os/backlog.md at R2481 BEFORE this suite and its module existed).
    # R2949 added AC-PAN12..AC-PAN13 (per-panel child-log namespace): the
    # stderr file R2948 kept - the only place a named refusal can come from -
    # was machine-wide per face id, so a second panel silently overwrote the
    # first one's evidence. The name now carries the panel's own pid and a
    # per-panel tag, the path is published in the start answer, and two panels
    # in one process and two real panel processes are both measured to coexist
    # (pre-registered in src/os/backlog.md at R2949 BEFORE the edit).
    # R2950 added AC-PAN14..AC-PAN15 (bounded logs + provable tag): a clean
    # teardown removes only the EMPTY log a panel wrote, a log with bytes
    # survives as evidence, a hard-killed panel deletes nothing, and the tag
    # uses a monotonic stamp plus a counter so a reused pid cannot mint the
    # same name again (pre-registered in src/os/backlog.md at R2950 BEFORE the
    # edit).
    # R2951 added AC-PAN16..AC-PAN17 (bounded pile + a tag that survives a
    # corrected clock): keeping every log with bytes bounded nothing, so an AGE
    # prune now removes only names past the bound whose writer is provably gone
    # or outlived by a reused pid, never a live writer's file and never one the
    # caller declares its own; the tag joined a boot-relative monotonic field,
    # so a wall clock stepped backwards still moves only one field
    # (pre-registered in src/os/backlog.md at R2951 BEFORE the edit).
    # R2952 added AC-PAN18..AC-PAN19 (a count bound joins the age bound, and
    # the prune stops waiting for a person): per face the newest
    # LOG_PRUNE_KEEP_N refusals survive and older ones past the cap go even
    # when young, while a live writer, a kernel refusal and the caller's own
    # path still keep; --prune-only runs one prune window with no panel
    # started and no port bound, so a scheduler can call it
    # (pre-registered in src/os/backlog.md at R2952 BEFORE the edit).
    # R2953 added AC-PAN20..AC-PAN21: the prune removes a file only when its
    # FIRST line is the marker its own name implies, so a hand-written
    # lookalike in the namespace is kept and our own logs are still bounded
    # (pre-registered in src/os/backlog.md at R2953 BEFORE the edit).
    # R2954 added AC-PAN22..AC-PAN24 (legacy residue): the markerless pile
    # R2953 created is published with its byte size instead of denied, the
    # only thing that deletes it is an operator flag the panel start path
    # cannot reach, and impersonation is out of scope by name with its gain
    # measured as zero (pre-registered in src/os/backlog.md at R2954 BEFORE
    # the edit).
    # R2955 added AC-PAN25..AC-PAN26 (the marker is the condition of birth):
    # one funnel creates a child log, writes the marker, reads the first bytes
    # back and compares them with the marker rebuilt from the NAME, refusing
    # by name and removing what it just made; the file keeps exactly one
    # write-open and the funnel runs before the handle reaches the child
    # (pre-registered in src/os/backlog.md at R2955 BEFORE the edit).
    # R2957 added AC-PAN30..AC-PAN32 (the window can be aimed): --root DIR
    # scopes BOTH halves of one --prune-only window at one folder, its absence
    # keeps the shipped line byte-identical (no root= token at all), an
    # unusable folder is refused rc=2 instead of printing an empty window that
    # reads as clean, and an aimed run provably does not fall back to the real
    # temp dir (pre-registered in src/os/backlog.md at R2957 BEFORE the edit).
    # R2958 added AC-PAN33..AC-PAN34 (the functions refuse too): the CLI has
    # refused an unusable --root since R2957, but prune_logs/purge_legacy
    # answered one with an EMPTY report - field for field what a clean folder
    # produces - so a Python caller reading a typo saw "clean". An explicit
    # scope now raises E_PANEL_SCOPE_NOT_DIR before any file is judged, a path
    # that is a FILE is refused just as well, the default scope (root=None,
    # this box's temp dir rather than a caller's claim) still answers, and the
    # HEAD bytes are measured answering with a report so the arm cannot be
    # argparse's rc=2 wearing a new name (pre-registered in src/os/backlog.md
    # at R2958 BEFORE the edit).
    # R2961: AC-PAN39..AC-PAN40 name the last tolerant scope. The DEFAULT
    # scope (root=None) still answered an unlistable temp dir with an empty
    # report, and the start path called print_prune(prune_logs()) unguarded,
    # so the two promises collided: an empty window had to stop reading as
    # clean without a panel start dying over a folder it did not choose.
    ("panel", os.path.join("test_panel.py"), 33),
    # R2956: R2955 closed the WRITER, not the NAMESPACE - any other module
    # could still create bigdomain-panel-child-* and either forge the marker
    # or leave a markerless file the prune must later count as legacy, which
    # is exactly the residue R2954 had to measure. src/sandbox/
    # panel_log_ns_scan.py bounds that with a static AST read over the shipped
    # tree: a write-capable creation site naming the stem outside the owner is
    # refused by name (and so is a module-level constant or a LOG_STEM borrow,
    # because that is the licence for the write), while the owner, the test
    # fixtures and the scanner itself are published as COUNTED exemptions
    # (why=owner|fixture|judge) instead of being skipped in silence.
    # AC-PAN27..AC-PAN29 were pinned in src/os/backlog.md BEFORE the scanner
    # and this suite existed. R2959 moved the exemption key off the basename
    # and onto the path relative to the scanned root: a module named panel.py
    # elsewhere, and a test_*.py outside sandbox/, were exempt under the old
    # rule and are refused now (AC-PAN35..AC-PAN36 pinned BEFORE that edit).
    # R2960 made a COMPOSED literal the stem (static evaluation of Constant,
    # BinOp(+) and constant-only f-strings), replaced the whole-stem candidate
    # prefilter with a word prefilter, and refused a returned stem as the same
    # licence a module-level binding is (AC-PAN37..AC-PAN38 pinned BEFORE it).
    ("panel-log-ns", os.path.join("test_panel_log_ns_scan.py"), 7),
    # R2938 added AC-PAN7..AC-PAN11 (declared ownership): the launcher hands
    # the panel the faces it already serves with the ports it measured, and the
    # panel refuses to start or stop them by name instead of forking the
    # sandbox (pre-registered in src/os/backlog.md at R2938 BEFORE the code).
    # the panel can also start the lobby: one process holding five sockets,
    # assigned up front and proved by its hub port (AC-LBY1..AC-LBY6
    # pre-registered in src/os/backlog.md at R2482 BEFORE this suite and the
    # lobby leg of panel.py existed).
    ("panel-lobby", os.path.join("test_panel_lobby.py"), 6),
    # browser lobby client (R2460, P-47-1b): the shipped WebSocket lobby gains
    # a page a person can open in a browser - GET /lobby/ plus a same-origin
    # config route that publishes the real ws port, with the frames the page
    # sends replayed against the real server (AC-LBP1..AC-LBP6 pre-registered
    # in src/os/backlog.md at R2460 BEFORE this suite existed).
    ("os-lobby-lobby-page", os.path.join("lobby", "test_lobby_page.py"), 6),
    # sandbox entry face (R2462, P-47 hub): the three openable faces - city,
    # lobby and the 19.9 checkout - finally have one door. GET /hub/ serves a
    # self-contained page and GET /hub/api/faces publishes the ports THIS
    # process really bound, so the page never guesses one; the checkout demo is
    # a separate process and the payload says so instead of claiming liveness.
    # (AC-HUB1..AC-HUB6 were pre-registered in src/os/backlog.md at R2462
    # BEFORE this suite, its module and the page existed. AC-HUB7 (R3332) asks
    # the shipped probe whether a listening port whose page answers 503 still
    # reads live - measured: it no longer does, and the old connect-only
    # reading is printed beside it. AC-HUB10 (R3338) budgets the connect and
    # the answer apart, so a dead face costs the short connect budget instead
    # of the whole HTTP timeout, with the same four verdicts and the silent
    # face still paying its read budget.)
    ("os-sandbox-hub", os.path.join("lobby", "test_hub_page.py"), 13),
    # one-click launcher (R3333): the board head asked for the proof to be
    # scriptized instead of hand-copied into qa/, and for a teardown reading
    # that can say a child really is gone. The suite runs the shipped launcher
    # twice - once clean (rc=0, gone=N/N) and once with a child that ignores the
    # stop file (rc=2, survivor named pid:exe) - so the clean reading is proved
    # to bite rather than assumed. (AC-OSB1..AC-OSB3 were pre-registered in
    # src/os/backlog.md at R3333 BEFORE this suite existed.) R3334 added AC-OSB6
    # for the previous run's port table: the reading is a real loopback connect,
    # and a recorded port that still answers makes the launcher refuse before it
    # spawns anything. R3335 added AC-OSB7 for attribution: an answering port is
    # read as ours when its previous face pid is still alive or when the hub
    # answers its own payload, as foreign when that pid is gone, and the payload
    # reader is proved load-bearing by a control that disables it. R3339 added
    # AC-OSB8 for OS-level ownership: the iphlpapi listen table names the process
    # that really holds each port, so a face whose recorded pid matches the
    # socket owner reads ours:sock-pid and one recorded against a different live
    # process reads foreign:sock-pid-other - the same socket answering both ways
    # depending only on the report, which is what makes the OS reading carry the
    # verdict instead of the report's self-description.
    ("os-sandbox-open", "test_open_sandbox.py", 10),
    # shard coverage (R3345): "the full battery has never been run" was carried
    # as a sentence while ninety shard legs already sat in qa/. The suite set is
    # read from this same registry, a suite counts as measured only from a
    # "SHARD row" line, rc!=0 stays red rather than being folded into green, the
    # newest reading follows the round in the evidence name instead of its mtime,
    # and orphan labels are named without ever counting as covered.
    ("os-shard-coverage",
     os.path.join("..", "os", "test_shard_coverage.py"), 12),
    # snapshot pin census (R3348): R3347 cleared two reds that were not product
    # defects but assertions writing the current shape of the tree into a number.
    # The corpus is every test_*.py (a UTF-8 BOM is its own dialect reading and
    # an unparsable file is named but never counted), a pin is a single-operator
    # int comparison against a counting expression, each pin is traced to
    # ambient / foreign / private / unknown with its basis, and --max-ambient is
    # a ratchet that is off unless asked for. (AC-SPC1..AC-SPC7 were
    # pre-registered in src/os/backlog.md at R3348 BEFORE this suite and the
    # tool existed.)
    ("os-snapshot-pin-census",
     os.path.join("..", "os", "test_snapshot_pin_census.py"), 7),
    # lobby room picker and event ledger (R2464): GET /lobby/api/rooms answers
    # the server OWN configured rooms (never a literal in the module or page),
    # the page gains a selector that subscribes the new room and releases the
    # old one, and an event ledger records every received frame. Rooms really
    # partition - proved by a stranger staying quiet - which is the behaviour a
    # visitor needs before three rooms mean anything.
    # (AC-RP1..AC-RP6 were pre-registered in src/os/backlog.md at R2464
    # BEFORE this suite, the module change and the page change.)
    ("os-lobby-room-picker", os.path.join("lobby", "test_lobby_rooms.py"), 8),
    # content-gate console (R2467): the shipped msgSecCheck stub became a face a
    # person can use - GET /gate/ serves the page from disk, /gate/api/contract
    # publishes the endpoint the real WeChat gate must satisfy, and
    # POST /gate/api/check runs the SHIPPED stub over the text and returns its
    # own response plus one derived http_decision taken from the stub own
    # is_risky / needs_review helpers, so the suggest-to-action mapping has one
    # owner and no second wordlist exists.
    # (AC-GC1..AC-GC6 were pre-registered in src/os/backlog.md at R2467
    # BEFORE this suite, its module and the page existed.)
    ("os-content-gate-console", os.path.join("lobby", "test_gate_console.py"), 6),
    # R2469: the token double-entry ledger becomes a face a person can use -
    # a self-contained console page over the SHIPPED ledger and the SHIPPED
    # reconcile.check_lines, so every booked tx and every one of the eight
    # checks is still owned by exactly one module.
    # (AC-LC1..AC-LC6 were pre-registered in src/os/backlog.md at R2469
    # BEFORE this suite, its module and the page existed.)
    ("os-ledger-page", os.path.join("ledger", "test_ledger_page.py"), 6),
    # R2473: the P-47-3b UGC pipeline becomes a face a person can use - a
    # self-contained console page over the SHIPPED pipeline/store/wordlist/review,
    # so the gate, the routing, the gray-zone desk and the pool keep exactly one
    # owner each. (AC-UGW1..AC-UGW6 were pre-registered in src/os/backlog.md at
    # R2473 BEFORE this suite, its module and the page existed.)
    ("ugc-console", os.path.join("ugc", "test_ugc_console.py"), 6),
    ("ledger", os.path.join("ledger", "test_ledger.py"), 11),
    ("ledger-props", os.path.join("ledger", "test_props.py"), 7),
    # props persist window: cross-restart byte-identical replay of
    # the inventory/balance read battery, restart-surviving gate
    # probes, post-restart continuation (new spend-bound grant,
    # credit consume + stack re-purchase), frozen provenance faces
    # + dup gate, pure-read law, third instance stability (AC-PSP1..
    # PSP7 pre-registered in state/queue/tech.md).
    ("ledger-props-persist", os.path.join(
        "ledger", "test_props_persist.py"), 7),
    # identity persist window: cross-restart byte-identical replay of
    # the wrapped identity face over venue+props engines (registry
    # immutability, 15 fail-closed probes, zero-cache recompute;
    # AC-IDP1..IDP7 pre-registered in state/queue/tech.md).
    ("ledger-identity-persist", os.path.join(
        "ledger", "test_identity_persist.py"), 7),
    ("ledger-incentive",
     os.path.join("ledger", "test_incentive.py"), 7),
    ("ledger-settlement",
     os.path.join("ledger", "test_settlement.py"), 7),
    # settlement persist window: optional sqlite mirror + read
    # family (manifest_view/claims_view/last_window_id), cross-
    # restart byte-identical replay, chain-anchor survival,
    # five fail-closed probes, default-path zero drift
    # (AC-SEP1..SEP7 pre-registered in state/queue/tech.md).
    ("ledger-settlement-persist", os.path.join(
        "ledger", "test_settlement_persist.py"), 7),
    ("ledger-venue", os.path.join("ledger", "test_venue.py"), 7),
    # venue persist window: cross-restart byte-identical replay of
    # the is_rented/tenant_of/occupancy_ledger read battery,
    # restart-surviving gate probes, post-restart continuation on a
    # freed slot and a termination-freed storefront window, frozen
    # faces + dup/full gates, pure-read law, third instance
    # stability (AC-VNP1..VNP7 pre-registered in state/queue/
    # tech.md).
    ("ledger-venue-persist", os.path.join(
        "ledger", "test_venue_persist.py"), 7),
    ("ledger-collectibles",
     os.path.join("ledger", "test_collectibles.py"), 7),
    ("ledger-expedite",
     os.path.join("ledger", "test_expedite.py"), 7),
    # expedite persist window: cross-restart byte-identical
    # replay of the queue/credit read battery, restart-surviving
    # gate probes, post-restart continuation recompute, frozen
    # faces + idempotent replay, pure-read law, third instance
    # stability (AC-EPP1..EPP7 pre-registered in state/queue/
    # tech.md).
    ("ledger-expedite-persist", os.path.join(
        "ledger", "test_expedite_persist.py"), 7),
    ("ledger-ads",
     os.path.join("ledger", "test_ads.py"), 7),
    # ads persist window: cross-restart byte-identical replay of
    # the lineup/holder/board read battery, restart-surviving
    # gate probes, post-restart continuation on a freed carousel
    # window and a freed naming window, frozen faces + dup/full
    # gates, pure-read law, third instance stability (AC-ASP1..
    # ASP7 pre-registered in state/queue/tech.md).
    ("ledger-ads-persist", os.path.join(
        "ledger", "test_ads_persist.py"), 7),
    ("ledger-observation",
     os.path.join("ledger", "test_observation.py"), 7),
    # observation persist window: cross-restart byte-identical
    # replay of the read-face battery, restart-surviving gate
    # probes, post-restart continuation recompute, frozen faces
    # + window isolation, pure-read law, third instance stability
    # (AC-OBP1..OBP7 pre-registered in state/queue/tech.md).
    ("ledger-observation-persist", os.path.join(
        "ledger", "test_observation_persist.py"), 7),
    ("ledger-identity",
     os.path.join("ledger", "test_identity.py"), 7),
    ("ledger-studio",
     os.path.join("ledger", "test_studio.py"), 7),
    ("ledger-metered",
     os.path.join("ledger", "test_metered.py"), 7),
    # R1954 metered cross-restart persist window: two-piece close->
    # reopen battery, restart-surviving gates, continuation
    # recompute, frozen anchors, pure-read law, third instance
    # (AC-MTP1..MTP7 pre-registered in state/queue/tech.md).
    ("ledger-metered-persist",
     os.path.join("ledger", "test_metered_persist.py"), 7),
    ("ledger-reports",
     os.path.join("ledger", "test_reports.py"), 7),
    # R1955 reports cross-restart persist window: two-piece close->
    # reopen battery, restart-surviving gates, continuation
    # recompute, frozen anchors, pure-read law, third instance
    # (AC-RPP1..RPP7 pre-registered in state/queue/tech.md).
    ("ledger-reports-persist",
     os.path.join("ledger", "test_reports_persist.py"), 7),
    ("ledger-effects",
     os.path.join("ledger", "test_effects.py"), 7),
    ("ledger-growth-archive",
     os.path.join("ledger", "test_growth_archive.py"), 7),
    # R1689 resident AI companion subscription face: monthly pass
    # idempotency + msgSecCheck pre-gate (injected SecGate, reference
    # not copy) + structural AIGC label + append-only memory archive
    # (AC-CP1..CP7 pre-registered in state/queue/explore.md).
    ("ledger-companion",
     os.path.join("ledger", "test_companion.py"), 7),
    # companion persist window: cross-restart byte-identical replay
    # of the can_/transcript/memory/subs read battery, restart-
    # surviving gate probes (dup-pass/denied/content/gate-fault/
    # bad-month), post-restart continuation (missing month pass +
    # new dialogue rounds + memory appends), frozen faces +
    # dup/denied/content gates, pure-read law, third instance
    # stability (AC-CMP1..CMP7 pre-registered in state/queue/
    # tech.md).
    ("ledger-companion-persist",
     os.path.join("ledger", "test_companion_persist.py"), 7),
    # R1691 UGC template marketplace face: listing idempotency +
    # msgSecCheck pre-gate (injected SecGate, reference not copy) +
    # integer-law revenue split (exactly one creator share tx per
    # purchase, floor+ordered-remainder zero loss, DB CHECK) +
    # purchaser-only immutable rating (AC-TM1..TM7 pre-registered
    # in state/queue/explore.md).
    ("ledger-tmarket",
     os.path.join("ledger", "test_tmarket.py"), 7),
    # R1693 solar-term / festival limited-event face: ads/venue
    # schedule-window convention (inclusive on both edges) +
    # per-account purchase-limit gate + event-wide edition cap (all
    # reject BEFORE the spend) + event-commemorative collectibles
    # linkage through the collectibles public API (AC-FE1..FE7
    # pre-registered in state/queue/explore.md).
    ("ledger-festival",
     os.path.join("ledger", "test_festival.py"), 7),
    # R1695 enterprise-showroom SaaS package face: the annual bundle
    # (storefront lease + giant-screen carousel rotation + visitor-
    # tour stop) granted through the venue/ads public APIs (two fee
    # rails, one spend each), replay/active-contract/subscriber-cap/
    # rotation-pre-read gates all before the first spend, platform-
    # side posture per Advertising-Law Article 56 (AC-SR1..SR7
    # pre-registered in state/queue/explore.md).
    ("ledger-showroom",
     os.path.join("ledger", "test_showroom.py"), 7),
    # R1696 sister-city cross-city visit face: twin-pair schedule
    # window registration + visit pass (one pass per resident per
    # pairing, window edges inclusive, replay/dup gates before the
    # spend) + merchant cross-city exposure with pair-wide slot cap +
    # window settlement through the SettlementFace public API
    # build/verify manifest reference (AC-SC1..SC7 pre-registered in
    # state/queue/explore.md).
    ("ledger-sistercity",
     os.path.join("ledger", "test_sistercity.py"), 7),
    # R1700 API open-platform developer-ecosystem face: the three
    # rings (per-developer deterministic key issuance through the
    # metered register_client public API, per-key UTC-month call
    # quota counted over immutable rows with zero UPDATE, billing
    # delegated wholesale to the metered public API) with every
    # reject firing before the charge (AC-DK1..DK7 pre-registered
    # in state/queue/explore.md).
    ("ledger-apidev",
     os.path.join("ledger", "test_apidev.py"), 7),
    # R1711 apidev key lifecycle: revocation fail-closed before the
    # billing ring, rotation with contract + balance carry-over
    # (same metered client) and anti-evasion window inheritance
    # over the full rotate_in ancestry, lifecycle events in a
    # separate sqlite file (zero ledger-schema touch)
    # (AC-KR1..KR8 pre-registered in state/queue/tech.md).
    ("ledger-apidev-lifecycle",
     os.path.join("ledger", "test_apidev_lifecycle.py"), 8),
    # R1712 apidev minute-window rate ring: per-key per-UTC-minute
    # cap (minute_cap, 0 = dark, legacy issue_key form unchanged),
    # rate gate between the kind gate and the monthly quota gate,
    # fired before the billing ring; minute/monthly readings stay
    # separate; ancestry (rotate_in chain) counted on the minute
    # ring too (rotation never resets it); rate gate precedes the
    # dup pre-check (AC-RT1..RT7 pre-registered in
    # state/queue/tech.md).
    ("ledger-apidev-rate",
     os.path.join("ledger", "test_apidev_rate.py"), 7),
    # R1728 apidev reject-tally read face: key-attributed call-chain
    # rejects (revoked/kind/rate/quota/dup gates + billing-ring
    # metered codes) land one immutable diagnostic event each in a
    # separate sqlite store (api_rejects.db, single writer, zero
    # ledger-schema touch); recording is best-effort (primary
    # reject contract sacred); tally read faces (reject_tally,
    # key_view, dev_board) aggregate at read time GROUP BY reason
    # over the current UTC month window; rotation attributes to
    # the exact key (AC-RJ1..RJ7 pre-registered in
    # state/queue/tech.md).
    ("ledger-apidev-reject",
     os.path.join("ledger", "test_apidev_reject.py"), 7),
    # R1729 apidev usage-log read cap: optional limit parameter
    # (0 = full-log behavior byte-stable); limit>0 bounds the
    # response to the most recent limit rows and adds the
    # overflow block (limit/total/returned/truncated); the
    # truncated window is the exact tail of the ascending
    # (called_utc, call_ref) order; key gate before argument
    # gate; dead keys stay readable (AC-UL1..UL7 pre-registered
    # in state/queue/tech.md).
    ("ledger-apidev-usagelog",
     os.path.join("ledger", "test_apidev_usagelog.py"), 7),
    # R1730 apidev reject-tally window-parameterized read: the
    # public reject_tally face takes an optional explicit
    # "YYYY-MM" window (None = current UTC month, byte-stable
    # with R1728); strict format gate fail-closed after the key
    # gate; historical/future windows are honest reads over the
    # immutable rows; embedded faces (key_view, dev_board) keep
    # the current-month default; dead keys stay readable
    # (AC-RJW1..RJW7 pre-registered in state/queue/tech.md).
    ("ledger-apidev-rejectwin",
     os.path.join("ledger", "test_apidev_rejectwin.py"), 7),
    # R1732 apidev usage-log window-filtered read: optional
    # explicit "YYYY-MM" window on the public usage_log face
    # (None = all-months behavior byte-stable with R1729); the
    # window filter applies before COUNT/LIMIT so the overflow
    # block total is the in-window row count; explicit-window
    # envelope adds an additive window key; strict format gate
    # fail-closed after the key gate and the limit gate; dead
    # keys stay readable (AC-UW1..UW8 pre-registered in
    # state/queue/tech.md).
    ("ledger-apidev-usagewin",
     os.path.join("ledger", "test_apidev_usagewin.py"), 8),
    # R1735 apidev usage by-kind window-count read: the read-face
    # family's third symmetric member (reject_tally counts by
    # reason, usage_log returns rows, this counts by API kind) --
    # the developer panel's "which kinds am I using this month"
    # face that quota_used's single total cannot answer; default
    # None reads the current UTC month through the same
    # _window_utc source as the quota ring, an explicit "YYYY-MM"
    # reads any month over the immutable rows; read-time GROUP BY
    # kind COUNT, zero new tables, zero UPDATE; exact-key
    # attribution (rotation does not inherit ancestor kinds);
    # embedded faces (key_view, dev_board) gain the current-month
    # profile additively and stay window-free (AC-RJW4 law)
    # (AC-UK1..UK7 pre-registered in state/queue/tech.md;
    # AC-UK8 month-rollover truth-preservation R1738).
    ("ledger-apidev-usagekind",
     os.path.join("ledger", "test_apidev_usagekind.py"), 8),
    # R1824 apidev lifecycle audit trace: the lifecycle store's
    # read-time audit face -- one key's own key_events timeline
    # (revoke/rotate_out/rotate_in with pair links) in
    # (event_utc, event_id) order, status and both pair links
    # derived from the same rows key_view reads (zero drift),
    # rotation chain walkable in both directions, dead keys
    # fully readable, embedded faces untouched (AC-RJW4 law)
    # (AC-TR1..TR7 R1824 + AC-TR8..TR14 R1875 explicit month-
    # window parameterization, pre-registered in tech.md).
    ("ledger-apidev-lifecycletrace",
     os.path.join("ledger", "test_apidev_lifecycle_trace.py"), 14),
    ("tourstate", os.path.join("tourstate", "test_tourstate.py"), 7),
    # R1702 ingest_lobby batched gate window: L1-first per row, one
    # check_batch call per (source, actor) group chunk, window-order
    # replay (AC-IL1..IL7 pre-registered in state/queue/tech.md)
    # R1703 ingest window watermark cap: max_ingest_window config
    # cap, beyond-cap rows stay unmarked and re-read next window
    # (AC-WC1..WC6 pre-registered in state/queue/tech.md)
    # R1704 window-order stabilization: explicit rowid tiebreak on the
    # intake reader, deterministic cap slicing under ts ties
    # (AC-OS1..OS5 pre-registered in state/queue/tech.md)
    ("ugc", os.path.join("ugc", "test_ugc.py"), 37),
    # R2908 msgSecCheck parameter face: the documented request/response table
    # (official .md channel) as data plus the fail-closed gate that reads it
    # (AC-MSF1..AC-MSF6 pinned in src/os/backlog.md R2908, landed same window)
    ("ugc-msgsec-face", os.path.join("ugc", "test_msgsec_face.py"), 6),
    # R2909: five - AC-MSW1..AC-MSW5 wire the documented msgSecCheck dialect
    # into the SHIPPED pipeline (three decision sites through one fail-closed
    # adjudicator), with a doctored-response red control, a contradiction
    # guard, a construction ceiling, a startup face read and non-regression.
    ("ugc-msgsec-wire", os.path.join("ugc", "test_msgsec_wire.py"), 5),
    # R2911: five - AC-MSFG1..AC-MSFG5 close the two decision-chain gaps R2910
    # named. Degraded branch DECLINED with the reason measured (no gate
    # response -> adjudicate(request, None) reads BLOCK), recovery branch
    # WIRED (a drained row re-enters the face before the post-gate flow) with
    # a doctored-BLOCK red control, plus receipt-shape and sibling regressions.
    ("ugc-msgsec-gaps", os.path.join("ugc", "test_msf_gaps.py"), 5),
    # R1681 sec-gate batch + degradation face: p95 profile, persistent
    # degraded banner queue (own sqlite file, R1254 precedent);
    # R1850 banner_queue read-cap (AC-SB8..SB12) 7 -> 12;
    # R1855 banner_queue window filter (AC-SB13..SB17) 12 -> 17;
    # R1860 rows_by_status/queue_counts window filter
    # (AC-SB18..SB22 pre-registered in state/queue/tech.md) 17 -> 22
    ("ugc-sec-batch", os.path.join("ugc", "test_sec_batch.py"), 22),
    # R1859 sec_batch banner_queue monthly-roll preservation example
    # (AC-SBR1..AC-SBR7 pre-registered in state/queue/tech.md)
    ("ugc-sec-batch-roll", os.path.join("ugc", "test_sec_batch_roll.py"), 7),
    # R1901 sec_batch banner_queue cap-window read cross-restart
    # persistence example (AC-SB23..AC-SB29 pre-registered in
    # state/queue/tech.md)
    ("ugc-sec-batch-bannerpersist",
     os.path.join("ugc", "test_sec_batch_bannerpersist.py"), 7),
    # R1906 sec_batch rows_by_status/queue_counts windowed read
    # cross-restart persistence example (AC-SB30..AC-SB36
    # pre-registered in state/queue/tech.md)
    ("ugc-sec-batch-rowpersist",
     os.path.join("ugc", "test_sec_batch_rowpersist.py"), 7),
    ("pay", os.path.join("pay", "test_pay.py"), 16),
    ("pay-v3", os.path.join("pay", "test_pay_v3.py"), 14),
    ("pay-v3-real", os.path.join("pay", "test_pay_v3_real.py"), 9),
    # R1678 V3 window boundary: inclusive delta==W both edges, one-past
    # rejects, per-channel parameterized boundary, in-window burned-
    # nonce replay gate, same boundary under verify_mode rsa
    # (AC-V3W1..W6 pre-registered in state/queue/tech.md).
    ("pay-v3-window", os.path.join("pay", "test_pay_v3_window.py"), 6),
    # R1706 payment-state notification face: W15/W10 channel consumption
    # (payment-success/refund dual timepoints, template-review gate
    # fail-closed pending CEO template ids, authorization budget,
    # daily cap, skipped_* banner queue; AC-PN1..PN7 pre-registered
    # in state/queue/tech.md)
    ("pay-notify", os.path.join("pay", "test_pay_notify.py"), 7),
    # R1871 banner_queue read-cap (R1706 successor): limit tail param,
    # raw-list default byte-preserved, five-key capped envelope, rowid
    # tiebreak, E_PN_BAD_LIMIT fail-closed gate (AC-PN8..PN15
    # pre-registered in state/queue/tech.md).
    ("pay-notify-bannerlimit",
     os.path.join("pay", "test_pay_notify_bannerlimit.py"), 8),
    # R1878 banner_queue month-window filter (R1871 successor):
    # window=None tail param, record-time substr(1,7) row filter,
    # window-before-COUNT/LIMIT (windowed total), additive envelope
    # window echo key, E_PN_BAD_WINDOW fail-closed gate
    # (AC-PN16..PN22 pre-registered in state/queue/tech.md).
    ("pay-notify-bannerwin",
     os.path.join("pay", "test_pay_notify_bannerwin.py"), 7),
    # R1883 banner_queue monthly-roll fidelity example (R1878
    # successor): pre-roll snapshot -> post-roll explicit old-month
    # read byte-identity, rowid tail-window frozen across the roll,
    # default-face drift to the new month, windowed total semantics
    # across the roll (AC-PN23..PN29 pre-registered in tech.md).
    ("pay-notify-bannerroll",
     os.path.join("pay", "test_pay_notify_bannerroll.py"), 7),
    # R1884 banner_queue capped-window read cross-restart
    # persistence example (R1883 reseed): close -> new instance ->
    # same-db reopen reproduces all five derived read faces
    # byte-identically (zero in-memory drift), default faces drift
    # to post-restart data while explicit-window October reads stay
    # frozen, double-restart stability, pure-read law
    # (AC-PN30..PN36 pre-registered in tech.md).
    ("pay-notify-bannerpersist",
     os.path.join("pay", "test_pay_notify_bannerpersist.py"), 7),
    # R1885 authorize budget_face/authorization_state read
    # cross-restart persistence example (R1884 reseed): close ->
    # new instance -> same-db reopen reproduces the eight derived
    # read faces byte-identically (zero in-memory drift), the R1740
    # revocation cutoff keeps excluding pre-cutoff grants/sends
    # after the restart (nothing_to_revoke no-op, post-cutoff
    # re-arm, revoke_ts provenance), exhausted-once stays honestly
    # not-revoked, double-restart stability, pure-read law
    # (AC-PN37..PN43 pre-registered in state/queue/tech.md).
    ("pay-authorize-persist",
     os.path.join("pay", "test_authorize_persist.py"), 7),
    # R1886 authorize idempotency-cache restart semantics example
    # (R1885 reseed): the authorize.py header boundary note
    # ("restart survival is out of sandbox scope - a post-restart
    # replay re-grants one fresh once unit at most, longterm stays
    # gate-idempotent") pinned live: in-TTL replay absorption with
    # the original grant_id preserved, cache keyed on request_id
    # only, honest FIFO cap eviction, TTL-expired replay re-grants
    # one fresh unit (re-accept is legitimate W15 semantics),
    # cross-restart once replay grants exactly one unit,
    # cross-restart longterm replay stays gate-idempotent
    # (already_longterm, zero new rows), second-restart boundary
    # stability + per-avatar grant-row closure
    # (AC-PN44..PN50 pre-registered in state/queue/tech.md).
    ("pay-authorize-idem",
     os.path.join("pay", "test_authorize_idem.py"), 7),
    # R1718 orders.py notify wiring (R1706 successor): post-commit
    # payment-success + refund-close notice attempts, never-break
    # degradation with envelope evidence, close_refund face
    # (AC-NW1..NW7 pre-registered in state/queue/tech.md).
    ("pay-notify-wiring", os.path.join("pay", "test_pay_notify_wiring.py"), 7),
    # R1719 W15 authorization report face: closes the grant_authorization
    # zero-caller gap (pay-domain bearer; lobby forwarding rejected -
    # ephemeral lobby actors cannot key budget the pay send path
    # consumes). authorize.py wraps the notify face (single-writer
    # discipline unchanged); notify.py gains the additive budget_face
    # read + deterministic same-second grant-id disambiguation
    # (R1719 suite first-run discovery). End-to-end: authorized budget
    # is truly consumed by the R1718-wired send path (AC-AZ1..AZ7
    # pre-registered in state/queue/tech.md).
    ("pay-authorize", os.path.join("pay", "test_authorize.py"), 7),
    # R1740 W15 revocation face (R1719 successor): the user-side
    # settings unsubscribe is an append-only cutoff event - live-only
    # budget semantics (whole (avatar,template) subscription dies:
    # longterm + remaining once units), re-subscribe cycle re-arms via
    # post-cutoff grants, nothing_to_revoke honest zero-row no-op,
    # additive authorization_state read face, authorize.revoke report
    # face with approved-not-gated stop semantics
    # (AC-VR1..VR7 pre-registered in state/queue/tech.md).
    ("pay-notify-revoke", os.path.join("pay", "test_notify_revoke.py"), 7),
    # R1746 pay reconcile control-plane revokes coverage (R1740
    # successor): revoke_ref dangling-reference check + revoke_dead
    # dead-account discipline in the pay reconcile, notify-db
    # three-state resolution (explicit > sibling auto > six-check
    # mode), fail-closed on an explicitly named missing db
    # (AC-RVC1..RVC7 pre-registered in state/queue/tech.md).
    ("pay-revoke-reconcile", os.path.join("pay", "test_pay_revoke_recon.py"), 7),
    # R1776 pay channel-status coverage matrix (read-face family; the
    # reconcile control plane stays the independent enforcement face):
    # dense per-channel x per-status cell counts, zero cells explicit,
    # deterministic order, out-of-domain observed pairs appended not
    # hidden (AC-CHM1..CHM7 pre-registered in state/queue/tech.md).
    ("pay-channel-matrix", os.path.join("pay", "test_channel_matrix.py"), 7),
    # R1784 pay channel-status matrix monthly window (R1776 successor;
    # window-parameterized read-face family, R1730/R1732 same law):
    # default None keeps the full-window dense matrix with zero drift,
    # an explicit strict-anchor 'YYYY-MM' restricts counts to the
    # creation month (ts_utc record-time stamp), out-of-domain pairs
    # stay appended-and-counted inside the window, zero caching
    # (AC-CW1..CW7 pre-registered in state/queue/tech.md).
    ("pay-channel-window", os.path.join("pay", "test_channel_window.py"), 7),
    # R1904 pay channel-status matrix cross-restart persistence example
    # window (R1889..R1903 persist family, same law): face close -> new
    # instance same db same config -> window/default reads byte-identical
    # to pre-close snapshots, new November orders re-derive the default
    # read (zero caching) while the old window stays frozen, third
    # instance reads pairwise identical; suite-only round, zero product
    # changes (AC-CW8..CW14 pre-registered in state/queue/tech.md).
    ("pay-channel-persist", os.path.join("pay", "test_channel_persist.py"), 7),
    # R1921 pay channel_status_matrix windowed-read cross-restart DELTA
    # faces (dedup ruling in state/queue/tech.md, claim line R1921):
    # post-restart refund migration per-cell follow (granted->closed),
    # out-of-domain observation row x window x dense orthogonality
    # across restart, historical-month fixture window across restart;
    # the R1904 carrier faces (pre-close==reopen identity, new-order
    # recompute, two-instance sequential reads) ride as control
    # anchors. Suite-only round, zero product changes
    # (AC-CHM8..CHM12 pre-registered in state/queue/tech.md).
    ("pay-channel-migrate-persist", os.path.join(
        "pay", "test_channel_migrate_persist.py"), 5),
    # R1723 refund conversion-share clawback (R1721 successor): the
    # token-side reverse of the pay_conversion forward entry on a
    # refund close - no overdraft ever (claw capped at min(forward,
    # current balance), the consumed portion stays pool-side via
    # spend->pool:reserve so the pool is net-whole), forward tx is the
    # amount authority (zero caller amounts), reverse books as
    # ref='refund:'+order_id / ref_type='order' / type='adjust' with
    # provenance memo, UNIQUE(ref,ref_type) = natural idempotency;
    # caller-built caller-owned wiring (conversion_clawback=None =
    # shipped byte-stable) + never-break post-commit + heal face
    # (AC-RC1..RC8 pre-registered in state/queue/tech.md).
    ("ledger-clawback", os.path.join("pay", "test_clawback_wiring.py"), 8),
    # R1957 clawback wiring read-face family cross-restart persistence
    # (R1952 reseed FIFO head): close->same-db reopen keeps every
    # read face byte-identical (balances, claw envelopes, replays,
    # gate codes, wired close_refund), append-only frozen anchors,
    # pure-read battery, third instance stable (AC-CKP1..CKP7
    # pre-registered in state/queue/tech.md).
    ("ledger-clawback-persist", os.path.join("pay", "test_clawback_persist.py"), 7),
    ("member", os.path.join("member", "test_member.py"), 16),
    ("member-entry", os.path.join("member", "test_entry_tier.py"), 7),
    # R1932 member entry-tier activation-receipt read-face family
    # cross-restart persistence (patron C-20260927-01 true path via a
    # suite-owned dock row, idempotent replay byte law with the honest
    # vouchers_opened absence, refund dead-source gate across
    # instances, double-restart identity; AC-ETP1..ETP7 pre-registered
    # in state/queue/tech.md).
    ("member-entrytier-persist",
     os.path.join("member", "test_entry_tier_persist.py"), 7),
    # R1721 close_refund entitlement-recovery linkage (R1718 successor):
    # pay read-face refunded annotation (status-derived, zero schema
    # touch), member activation gate, revoke_refunded face (existing
    # active->expired legal edge + refund-recovery audit provenance),
    # birth-cert re-judge on non-refunded grants, caller-built recovery
    # wiring with never-break degradation + crash-window heal
    # (AC-RR1..RR7 pre-registered in state/queue/tech.md).
    ("member-refund-recovery",
     os.path.join("member", "test_refund_recovery.py"), 7),
    # R1774 member expiring-soon board: pre-expiry prediction pure-read
    # derived face (window-parameterized inclusive both edges, days_left
    # floor, reminder due-window alignment = honest superset; reminder
    # scan consumption candidate; AC-ES1..ES7 pre-registered in
    # state/queue/tech.md).
    ("member-expiring",
     os.path.join("member", "test_expiring_soon.py"), 7),
    # R1779 reminder due-scan read-face wiring (R1774 successor): the
    # renewal-due scan consumes the member pre-expiry board through
    # an injected callable (single window-derivation source; due =
    # the board's still-running subset, boundary row honest-superset)
    # - the reminder module's own SQL + window arithmetic (second
    # derivation) is cleared and its direct member read dock is
    # gone (AC-RW1..RW7 pre-registered in state/queue/tech.md).
    ("member-reminder-scanwire",
     os.path.join("member", "test_reminder_scan_wire.py"), 7),
    # R1782 reminder banner board (R1779 successor): pure-read derived
    # aggregation over the persistent degraded in-app fallback queue -
    # one board row per avatar holding skipped_* rows, dense status/
    # reason zero grids, deterministic census-key ascending order,
    # member-family compliance envelope, live derivation
    # (AC-BQ1..BQ17 pre-registered in state/queue/tech.md; the R1851
    # read-cap extension adds AC-BQ8..BQ12 - limit tail param with the
    # four-key additive overflow block; the R1856 month-window filter
    # adds AC-BQ13..BQ17 - window tail param, full-scope month cut,
    # E_REM_BAD_WINDOW fail-closed gate, window-x-cap orthogonality).
    ("member-banner-board",
     os.path.join("member", "test_banner_board.py"), 17),
    # R1861 member banner_board month-roll fidelity example: frozen
    # explicit-ts true product path across the Oct->Nov boundary -
    # new-month landing, old-month byte preservation, immutable-row
    # no-loss + telescoping totals, window-x-cap-x-roll orthogonality
    # (AC-MB1..MB7 pre-registered in state/queue/tech.md).
    ("member-banner-roll",
     os.path.join("member", "test_banner_board_roll.py"), 7),
    # R1866 member banner_queue window param (AC-MB8..MB14
    # pre-registered in state/queue/tech.md): raw row face month
    # filter - default byte-preservation + mirror-SQL equality,
    # 14 bad-window fail-closed, honest empty window, cross-month
    # byte preservation + zero mutual leakage, telescoping partition
    # + board-total interlock, pure-read + hygiene.
    ("member-banner-queue-window",
     os.path.join("member", "test_banner_queue_window.py"), 7),
    # R1872 member banner_queue read-cap (AC-MB15..MB22
    # pre-registered before code; tail limit param, additive
    # five-key envelope + window echo key, E_REM_BAD_LIMIT reused).
    ("member-banner-queue-limit",
     os.path.join("member", "test_banner_queue_limit.py"), 8),
    # R1879 member banner_queue capped+windowed monthly-roll
    # fidelity example (AC-MB23..MB29 pre-registered before code;
    # pre-roll snapshot -> post-roll explicit old-month cap-window
    # read byte-identity, default-cap drift to the new window,
    # window-total immutability across the roll).
    ("member-banner-queue-caproll",
     os.path.join("member", "test_banner_queue_caproll.py"), 7),
    # R1889 member banner_queue cap-window read cross-restart
    # persistence example (AC-MB30..MB36 pre-registered before
    # code; close -> same cfg same db reopen: October cap-window
    # envelope byte-identity, default-cap restoration, one new
    # November row = window-isolation across restart, dual live
    # instances sequential read identity, pure-read law across
    # the restart boundary).
    ("member-banner-queue-persist",
     os.path.join("member", "test_banner_queue_persist.py"), 7),
    # R1894 member banner_board capped+windowed read cross-restart
    # persistence example (R1889 reseed): face close -> same cfg
    # same db reopen; oct capped-window envelope (window echo +
    # cap block) == pre-close snapshot byte-identical; default
    # capped/bare reads recover; one new november row recomputes
    # the default face while the old window stays frozen (window
    # aggregates follow the window); dual live instances read
    # identical. (AC-BQ18..AC-BQ24 pre-registered in the R1894
    # tech.md claim row; suite-only round, product untouched.)
    ("member-banner-board-persist",
     os.path.join("member", "test_banner_board_persist.py"), 7),
    ("watermark", os.path.join("watermark", "test_watermark.py"), 5),
    ("watermark-robust",
     os.path.join("watermark", "test_watermark_robust.py"), 6),
    # R1680 DCT-domain parameter sweep: quantization-step (d1) x
    # repetition-factor (wm_size) grid, BER profile + PSNR cost +
    # near-survival band map (AC-DS1..DS6 pre-registered in
    # state/queue/tech.md; AC-DS7 = round-carried, AC-W4 precedent).
    ("watermark-sweep",
     os.path.join("watermark", "test_watermark_sweep.py"), 6),
    # R1707 scale-family template-alignment recovery experiment
    # (R1680 negative-verdict successor; verdicts recorded in suite)
    ("watermark-scale-recover",
     os.path.join("watermark", "test_scale_recover.py"), 7),
    # R1725 unknown-factor grid: four non-integer factors {0.7x/0.85x/
    # 1.1x/1.5x} through the full blind search domain (0.3, 2.2);
    # hit-rate reading, negative verdicts lawful (AC-UKF1..UKF7
    # pre-registered in state/queue/tech.md).
    ("watermark-scale-unknown",
     os.path.join("watermark", "test_scale_unknown.py"), 6),
    # R1747 search-refinement experiment on the R1725 IMPROVED 0.7x
    # case: search_num expansion {500,1000} + two-round window
    # narrowing; negative verdict (refinement cannot reach the 0.10
    # band; residual = interpolation information loss) lawful per
    # pre-registration (AC-UKR1..UKR6 in state/queue/tech.md).
    ("watermark-scale-refine",
     os.path.join("watermark", "test_scale_refine.py"), 6),
    ("dual-track", os.path.join("watermark", "test_dual_track.py"), 7),
    # R1778 binding-bit independence probe: 1-bit preimage perturbations
    # avalanche the SHA-256-bound payload (registered band [0.35, 0.65])
    # with pairwise independence across the bit-position sweep, and the
    # R593 forgery floor (0.40) holds at single-bit granularity while
    # perturbed seals still roundtrip exactly (AC-BI1..BI7
    # pre-registered in state/queue/tech.md).
    ("watermark-bindbit",
     os.path.join("watermark", "test_bind_bit.py"), 7),
    # R1783 two-bit crosstalk probe (successor of the R1778 single-bit
    # basis): C(8,2) simultaneous two-bit preimage flips stay inside the
    # avalanche band and within crosstalk slack of their component
    # single-bit readings (AC-BD1..BD7 pre-registered in
    # state/queue/tech.md).
    ("watermark-dualbit",
     os.path.join("watermark", "test_dual_bit.py"), 7),
    ("opsreview", os.path.join("opsreview", "test_opsreview.py"), 7),
    ("liveroom", os.path.join("liveroom", "test_liveroom.py"), 10),
    # R1063 fan-out expansion: five suites shipped after R595 but never
    # wired into this runner (the fan-out had drifted behind the shipped
    # modules). Pure wiring - the suite files themselves are unchanged.
    # benchgate/compliance run unittest-style; R2857 gave both of them (and
    # os-ledger-tokens-prefix-repair) one PASS/FAIL line per test method so the
    # runner reports detail=yes instead of detail=none. Their criteria counts
    # are their test-method counts, and benchgate's was stale at 11 while the
    # suite ran 12 - the suite is the authority, so the row moved to 12.
    ("benchgate", os.path.join("benchgate", "test_bench_gate.py"), 12),
    ("citymodel", os.path.join("citymodel", "test_scenario.py"), 10),
    ("compliance",
     os.path.join("compliance", "test_sku_compliance_map.py"), 15),
    ("minors", os.path.join("minors", "test_minors.py"), 19),
    ("minors-wiring", os.path.join("minors", "test_wiring.py"), 70),
    # minors persist window: cross-restart byte-identical replay of
    # the day_readout/residents_readout battery, restart-surviving
    # gate probes, post-restart continuation recompute + new-minor
    # registration on the reopened instance, frozen history face +
    # cross-restart idempotent replay + per-(resident,date) ref
    # domain law, pure-read law, third instance stability
    # (AC-MGP1..MGP7 pre-registered in state/queue/tech.md).
    ("minors-persist", os.path.join(
        "minors", "test_minors_persist.py"), 7),
    # R1676 schema-migrate: sandbox-wide schema versioning migrator
    # (PRAGMA user_version chain, ALTER-free rebuild, dual-phase verify;
    # AC-LM1..LM11 pre-registered in state/queue/tech.md).
    ("schema-migrate", "test_schema_migrate.py", 21),
    # R1713 fingerprint-regen: baseline fingerprint regenerator for
    # migration_chains.json (live-constructor re-derivation, drift is
    # FAIL; AC-BF1..BF7 pre-registered in state/queue/tech.md).
    ("fingerprint-regen", "test_fingerprint_regen.py", 16),
    # R1714 reconcile-daily-sentinel: schema-drift sentinel wired into
    # the daily wrapper (fingerprint_regen --check appended to the dated
    # evidence log; daily exit aggregation; AC-FS1..FS6 pre-registered in
    # state/queue/tech.md). R1737 extends with the elapsed-tail checks
    # (fs7/fs8, AC-SN1) -> criteria 6->8.
    ("reconcile-daily-sentinel", "test_reconcile_daily_sentinel.py", 8),
    # R1708 suite-matrix default-evidence discovery-face fix (R1695
    # naming gap: old face globbed reconcile-all-R*.log only; new face
    # walks qa/*.log newest-first with four fail-closed eligibility
    # checks; AC-SM1..SM7 pre-registered in state/queue/tech.md).
    # R1709 AC-TIE1..TIE7: same-mtime tie-break coverage (+5 cases).
    # R1749 AC-EF1..EF6: stale --check evidence-face comparison +
    # face-mismatch hint (+1 case; seed = R1739 same-run stale x2).
    # R3148 AC-SM8: the live matrix document has ONE writer - the gate law
    # at src/os/suite_matrix_reconcile.py; a default --out run is refused by
    # name and leaves the document byte- and mtime-identical (+1 case).
    # R3149 AC-SM9: the same ownership covers the READ face - a default
    # --check is refused by name at exit 5 naming the judging command, while
    # docs passed via --out keep --check (+1 case).
    # R3151 AC-SM11: ownership is decided by FILE identity, so a hard link is
    # the same document and an unconfirmable target is refused under its own
    # name; own docs and write-a-new-file paths keep every face (+1 case).
    ("suite-matrix-discovery", "test_suite_matrix.py", 20),
    # R1715 runner-profile daily variant: --daily face (discovery
    # restricted to reconcile-daily-*.log evidence, separate
    # runner-profile-daily-baseline.json; sentinel-section parser
    # inertia; AC-RD1..RD6 pre-registered in state/queue/tech.md).
    # R1737 extends with the sentinel-elapsed consumption checks
    # (sn1..sn4, AC-SN2..SN4) -> criteria 8->12.
    ("runner-profile-daily", "test_runner_profile_daily.py", 12),
    # R1733 reconcile-daily profile step: runner_profile --daily --check
    # appended to the dated evidence log after the sentinel; observation
    # window records the profile exit without gating the day (AC-PD1..PD7
    # pre-registered in state/queue/tech.md).
    ("reconcile-daily-profile", "test_reconcile_daily_profile.py", 7),
    # R1848 reconcile-daily census step: qa_writer_census --check
    # appended to the dated evidence log after the profile step;
    # baseline-present drift FLAG gates the day (exit 2/3 FAIL),
    # missing baseline is an honest INFO face (recorded, never
    # gating); daily exit aggregates runner -> sentinel -> census
    # (AC-WCD1..WCD7 pre-registered in state/queue/tech.md).
    ("reconcile-daily-census", "test_reconcile_daily_census.py", 8),
    # R1750 collectibles public-showcase face: append-only place/retract
    # event ledger (zero UPDATE, derived display state, one item one
    # window), dock-verified ownership over the collectibles rows,
    # zero token movement, caption msgSecCheck pre-gate, permanent
    # chronicle + derived tour (AC-SH1..SH7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase",
     os.path.join("ledger", "test_showcase.py"), 7),
    # R1751 showcase curation theme face: multi-showcase grouping
    # register (append-only, immutable, position 1..N), themed tour
    # with global stop numbering across member showcases, showcase
    # facts read exclusively through the ShowcaseFace public API
    # (reference, not copy), member existence fail-closed, zero
    # token movement, zero UPDATE (AC-CU1..CU7 pre-registered in
    # state/queue/explore.md). R1753 adds the theme heat board
    # hot_board pure-read derived ranking (heat = member on-display
    # sums, deterministic (-displayed_total, curation_id) sort,
    # zero RNG, zero writes) - AC-HB1..HB5 same row, criteria
    # 7 -> 12. R1770 adds the board rank-change diff hot_board_delta
    # movement face over two caller-held snapshots (four states
    # rise/fall/entered/dropped, steady rows omitted, zero storage,
    # single hot_board() derivation source) - AC-HD1..HD7 same row,
    # criteria 12 -> 19. R1970 adds the zero-heat cold board
    # cold_board honest inverse filter of the heat board (single
    # live hot_board() derivation source, zero second aggregation
    # engine, curation_id ASC rank 1..N, honest empty board over
    # zero-curation and all-hot worlds) - AC-CB1..CB5 same row,
    # criteria 19 -> 24.
    ("ledger-curation",
     os.path.join("ledger", "test_curation.py"), 24),
    # R1923 curation hot_board cross-restart persistence example
    # window: the theme heat board is pure-derived over THREE
    # databases (curation registry + live showcase display state
    # + ledger ownership), so the suite pins derived purity across
    # full-stack instance restarts - pre-close envelope byte-
    # identical to the reopened read, zero-cache recompute with
    # rank flips and curation_id tie-break following after a
    # post-restart placement/retract, third-instance sequential
    # reads byte-identical, pure-read law across restarts,
    # manual-SQL second-derivation cross, product-file sha256
    # double-proof (suite-only round, zero product changes)
    # (AC-HBP1..HBP6 pre-registered in state/queue/tech.md).
    ("ledger-curation-hotpersist",
     os.path.join("ledger", "test_curation_hotpersist.py"), 6),
    # R1972 curation cold_board cross-restart persistence example
    # window (R1970-reseeded explore-queue row claimed by R1972):
    # the zero-heat cold shelf is the honest inverse filter of the
    # heat board, pure-derived over THREE databases (curation
    # registry + live showcase display state + ledger ownership),
    # so the suite pins derived purity across full-stack instance
    # restarts PLUS cold<->hot migration continuation - pre-close
    # envelope byte-identical to the reopened read, cold->hot
    # (placement into a cold theme's member showcase) and
    # hot->cold (retracting a hot theme to zero) both recomputed
    # zero-cache with the cold/hot complementarity law held after
    # every migration step, third-instance sequential reads
    # byte-identical, pure-read law across restarts, manual-SQL
    # second-derivation cross, product-file sha256 double-proof
    # (suite-only round, zero product changes)
    # (AC-CZP1..CZP6 pre-registered in state/queue/explore.md).
    ("ledger-curation-coldpersist",
     os.path.join("ledger", "test_curation_coldpersist.py"), 6),
    # R1974 curation combined hot+cold dual board read face
    # (R1972-reseeded explore-queue row claimed by R1974): one
    # envelope presenting the heat board and the cold shelf side
    # by side - the hot/cold complementary law made visible in a
    # single read. Single derivation source = ONE live
    # hot_board() call (reference face, not a copy): hot zone =
    # heat>0 rows re-ranked 1..M with the parent
    # (-displayed_total, curation_id) order preserved by the
    # filter, cold zone = zero-heat rows re-ranked 1..K in
    # curation_id ASC (the cold_board law); zones disjoint by
    # construction, union == full snapshot row set (M+K==N),
    # envelope keys/totals/disclaimer contract, zero-curation
    # honest empty double board, all-hot and zero-heat boundary
    # worlds, double-read byte identity, curation+showcase
    # face close -> reopen over same dbs with the derived read
    # byte-identical to the pre-close snapshot, ledger_tx and
    # registry row-count invariance across every read, combined
    # face source pure ASCII + zero UPDATE + zero network
    # imports
    # (AC-CJ1..CJ7 pre-registered in state/queue/explore.md).
    ("ledger-curation-combined",
     os.path.join("ledger", "test_curation_combined.py"), 7),
    # R1975 curation combined hot+cold dual board cross-restart
    # persistence example window (R1974-reseeded explore-queue
    # row claimed by R1975): the joint read is pure-derived over
    # THREE databases (curation registry + live showcase display
    # state + ledger ownership) from ONE live hot_board() call,
    # so the suite pins the joint-read derived purity across
    # full-stack instance restarts PLUS cold<->hot migration
    # continuation on both zones at once - pre-close envelope
    # byte-identical to the reopened read (single derivation
    # source, zero in-memory drift), cold->hot (placement into a
    # cold theme's member showcase) and hot->cold (retracting a
    # hot theme to zero) both recomputed zero-cache with the
    # disjoint-union partition law and the live-hot_board
    # single-source cross held after every migration step,
    # third-instance sequential reads byte-identical, pure-read
    # law across restarts, manual-SQL second-derivation cross,
    # product-file sha256 double-proof (suite-only round, zero
    # product changes)
    # (AC-CDP1..CDP6 pre-registered in state/queue/explore.md).
    ("ledger-curation-combinedpersist",
     os.path.join("ledger", "test_curation_combinedpersist.py"), 6),
    # R1976 curation combined hot+cold dual board boundary-world
    # cross-restart persistence example window (R1975-reseeded
    # explore-queue row claimed by R1976): the persist-family
    # laws pinned across the THREE boundary worlds of the joint
    # read (AC-CJ4 boundary confluence) - zero-curation world
    # (honest empty both zones), all-hot world (cold zone empty)
    # and zero-hot world (hot zone empty). Each boundary world
    # is closed full-stack and reopened on the same three db
    # paths with the joint read byte-identical to the pre-close
    # snapshot (single derivation source, zero in-memory drift);
    # the world-to-world transitions (all-hot -> zero-hot by
    # retraction, zero-hot -> mixed by re-placement) recompute
    # zero-cache ON the reopened instances with the
    # disjoint-union partition law and the live hot_board
    # single-source cross held after every step; a fifth-instance
    # sequential read pair is byte-identical (re-read purity);
    # pure-read law across every read batch; product-file
    # sha256 double-proof (suite-only round, zero product
    # changes)
    # (AC-CBW1..CBW6 pre-registered in state/queue/explore.md).
    ("ledger-curation-combinedboundary",
     os.path.join("ledger", "test_curation_combinedboundary.py"), 6),
    # R1996 curation combined hot+cold dual board MONTH-WINDOW
    # scoped read face (R1976-reseeded explore-queue row claimed
    # by R1996): an optional explicit strict YYYY-MM window
    # re-scopes the single hot_board(window) call through the
    # NEW ShowcaseFace public read face showcase_view_window
    # (reference, not copy, zero second aggregation engine);
    # window heat counts only items whose latest window-recorded
    # event is a place (the record-time law - a september
    # placement with zero october records stays off the october
    # window while remaining on the live board; an october
    # placement retracted in november is displayed in october
    # and not in november); registry stays the dense axis (every
    # registered curation boards; out-of-range month = honest
    # empty hot zone + all-cold shelf); registration month never
    # decides the board month (november-registered theme boards
    # in the october window); window gate fires before any read
    # with the dedicated E_CU_BAD_WINDOW / E_SH_BAD_WINDOW
    # family codes over 13 malformed forms; default None form
    # byte-for-byte the R1974/R1753 contracts (only an explicit
    # window adds the envelope window key); double-read
    # determinism + full-stack close/reopen byte identity;
    # pure-read law + hygiene machine-checked
    # (AC-CJM1..CJM7 pre-registered in state/queue/explore.md).
    ("ledger-curation-combinedmonth",
     os.path.join("ledger", "test_curation_combinedmonth.py"), 7),
    # R1926 curation registry / tour read-face family
    # cross-restart persistence example window (R1923-reseeded
    # tech-queue row claimed by R1926): active_curations
    # registry board + curation_view facts/members read +
    # curation_tour global stop-numbered tour - CurationFace
    # close -> new instance over the SAME ShowcaseFace and the
    # same curation db: pre-close three-form snapshots ==
    # reopened reads byte-identical, zero-cache recompute after
    # a post-restart placement and a post-restart new
    # registration, third-instance sequential reads
    # byte-identical, pure-read law, manual-SQL cross,
    # product-file sha256 double-proof (suite-only round)
    # (AC-CRP1..CRP7 pre-registered in state/queue/tech.md).
    ("ledger-curation-regpersist",
     os.path.join("ledger", "test_curation_regpersist.py"), 7),
    # R1752 citizen civic-behavior points face: earned-only points
    # inside the counts-vs-tokens isolation law (constructor takes
    # NO ledger reference - token domain structurally out of reach),
    # idempotent earn rows with per-day anti-farming cap, fail-closed
    # redemption (derived balance gate, cosmetic one-grant-per-account),
    # own civic_grants table on the props-domain adjacency verdict
    # (props grant path is token-spend-bound, never copied), zero
    # UPDATE, zero back-flow/transfer verbs (AC-CV1..CV7
    # pre-registered in state/queue/explore.md). R1754 honor roll
    # extension: annual honor_board(year) pure-read derivation with
    # deterministic (-points, account_id) ordering, cross-year
    # isolation and the platform-side honor-certificate linkage
    # candidate judgment (AC-HN1..HN6 pre-registered in the R1754
    # explore-queue row), plus the 1224 competition-rank
    # presentation face with the row-count-based grant-slice
    # judgment (AC-HR1..HR7 pre-registered in the R1769 row).
    ("ledger-civicpoints",
     os.path.join("ledger", "test_civicpoints.py"), 20),
    # R1755 annual civic honor certificate grant face: pure
    # orchestration over two public faces (civic honor_board read +
    # collectibles issue_certificate/collection) - zero own storage,
    # zero SQL in the module, top-N slice derived from the board's
    # deterministic order, one-per-account-per-year idempotency
    # internalized by the collectibles duplicate law (E_CL_DUP
    # converges to an already-skip), permanent certificates that
    # survive board moves, platform-side posture with zero resident
    # text, zero token movement (AC-HC1..HC7 pre-registered in the
    # R1755 explore-queue row).
    ("ledger-honorcert",
     os.path.join("ledger", "test_honorcert.py"), 7),
    # R1979 honor yearbook certified-only roster read face:
    # single-source derivation from the honor_certs read face
    # (zero own board walks, zero own collection reads), keeps
    # certified members in board order with the certificate
    # provenance echo (item_id) and live board rank; board-scoped
    # honest derivation limit (off-board certificate holders
    # stay outside the view, the certificate itself is permanent
    # in the collectibles domain); zero-certified year returns an
    # honest empty roster; pure read (zero writes, zero storage,
    # zero token movement, zero RNG) (AC-HY1..HY7 pre-registered
    # in the R1979 explore-queue claim row).
    ("ledger-honorcert-yearbook",
     os.path.join("ledger", "test_honorcert_yearbook.py"), 7),
    # R1927 civic honor-board cross-restart persistence example
    # window (R1926-reseeded tech-queue row; the R1925 law): the
    # honor_board / honor_board_competition read faces derive
    # purely from the append-only civic_earns rows, so a face
    # close -> new instance over the same civic.db must reproduce
    # the six pre-close forms byte-identically (2025 dense + comp
    # with a 1224 tie, 2026 dense + comp, empty-year honest []),
    # recompute zero-cache after post-restart earns (order flip +
    # same-account cross-year coexistence with the old-year board
    # frozen), and hold through a second restart third instance;
    # pure-read law + manual-SQL cross + civicpoints.py sha256
    # double-proof (AC-CVP1..CVP7 pre-registered in the R1927
    # tech.md claim row; suite-only round, zero product changes).
    ("ledger-civicpersist",
     os.path.join("ledger", "test_civic_persist.py"), 7),
    # R1759 developer revenue-share gradient face: settlement chain
    # composed onto the IncentiveFace proper (band walk / collar /
    # budget pro-rata / window idempotence - structure reuse, zero
    # reimplementation) with the developer-ecosystem layers on top:
    # registry gate through the DevKeyFace.dev_board public read
    # face, usage-attribution intake from quota_used, devshare-
    # prefix window namespace (cross-face idempotence through the
    # shared incentive_windows table), read-only dock history face
    # (AC-DS1..DS7 pre-registered in state/queue/explore.md).
    ("ledger-devshare",
     os.path.join("ledger", "test_devshare.py"), 7),
    # R1763 explore-queue row: developer API marketplace face -
    # listing idempotence + registry gate (DevKeyFace.dev_board
    # public read face, before the content gate so off-register
    # publishers burn zero msgSecCheck calls), purchase with the
    # integer split law (incentive per-entry one-share structure
    # reuse), purchaser-only rating; SecGate pre-gate on
    # title/description (AC-AM1..AM7 pre-registered in
    # state/queue/explore.md).
    ("ledger-apimarket",
     os.path.join("ledger", "test_apimarket.py"), 7),
    # R1764 explore-queue row: city public dataset subscription
    # face - window law (monthly YYYY-MM / quarterly YYYY-QN, \Z
    # hard anchor per the R1748 lesson) + one-spend-per-
    # (account,dataset,window) subscription idempotency (the
    # observation R623 monthly-window judgement reused) +
    # permission-gate delivery with re-download voucher rows and
    # structural de-identification (the reports R627 law: the
    # delivered bundle carries exactly the descriptor key set,
    # zero foreign SELECT); platform-side registration posture
    # (AC-DSB1..DSB7 pre-registered in state/queue/explore.md).
    ("ledger-datasub",
     os.path.join("ledger", "test_datasub.py"), 7),
    # R1766 resident proposal co-signature face: proposal registry
    # with msgSecCheck pre-gate on resident free text (injected
    # SecGate, reference not copy) + one-sign-per-resident window
    # gate (inclusive both edges, ads/venue convention, self-sign
    # and re-sign rejected before any row) + read-time derived
    # qualification with the threshold-crossing sign awarding the
    # proposer one memorial certificate through the collectibles
    # public API (E_CL_DUP internalized, platform pre-award does
    # not double-issue) - zero token movement by structure (no
    # ledger reference exists in the module at all)
    # (AC-PP1..PP7 pre-registered in state/queue/explore.md).
    ("ledger-proposal",
    os.path.join("ledger", "test_proposal.py"), 12),
    # R1956 proposal cross-restart persist window: two-piece close->
    # reopen battery (byte-identical views/board/two-table SQL),
    # restart-surviving gates same-code, continuation recompute
    # (crossing award post-restart, new registration, board rowid
    # append), frozen anchors + replay gate, pre-award idempotence
    # across restart, pure-read law, third instance
    # (AC-PLP1..PLP7 pre-registered in state/queue/tech.md).
    ("ledger-proposal-persist",
     os.path.join("ledger", "test_proposal_persist.py"), 7),
    # R1958 tech-queue FIFO head claim (R1953 reseed row): UGC
    # creator incentive gradient allocator - cross-restart
    # persistence of the settlement read family: anchor world
    # (budget-binding window with exact pro-rata integer landing,
    # collar-binding window), two-piece close -> reopen byte-
    # identical battery (window projection + balances + incentive
    # tx join; settled_utc frozen stamps compared in-run),
    # restart-surviving seven-gate reject batch (same codes same
    # order, all before any write), continuation recompute
    # (W3 rides alongside frozen windows, zero-cache), frozen
    # anchors + replay gates, pure-read law, third instance
    # (AC-ICP1..ICP7 pre-registered in state/queue/tech.md).
    ("ledger-incentive-persist",
     os.path.join("ledger", "test_incentive_persist.py"), 7),
    # R1767 explore-queue row: virtual event ticket face - the
    # liveroom paid-admission variant over the festival schedule-
    # window convention: session registry (UNIQUE key, declared
    # AIGC label), in-window ticket purchase with replay /
    # per-account-limit / capacity gates all before the one spend,
    # and the admission check-in gate (no ticket = no entry, the
    # liveroom unattended-admission law; check-in appends one row
    # per (session, account) and moves zero tokens)
    # (AC-ET1..ET7 pre-registered in state/queue/explore.md).
    ("ledger-eventtickets",
     os.path.join("ledger", "test_eventtickets.py"), 14),
    # R1826 audit-board month-window parameterization: the
    # event_audit_board read gains the R1730/R1793 window family
    # law - default None keeps the full-window envelope
    # byte-identical; an explicit YYYY-MM window filters
    # sold/revenue by purchased_utc and admitted by checked_utc
    # (record-time provenance stamps); no_show in a windowed
    # read is the end-of-window snapshot (structurally
    # non-negative under the per-pair purchase-precedes-check-in
    # flow law; the in-window net flow is never surfaced under
    # the registered field name); admission_rate stays the
    # window-filtered ratio under the zero-sold guard; malformed
    # windows fail closed E_ET_BAD_ARGS before any read
    # (AC-EAW1..EAW7 pre-registered in state/queue/tech.md).
    ("ledger-eventtickets-boardwin",
     os.path.join("ledger", "test_eventtickets_boardwin.py"), 7),
    # R1840 event-ticket audit-board read-cap parameterization:
    # default limit=0 keeps the full board byte-identical; a
    # positive limit keeps the last N sessions in session_key
    # ascending order (the tail window = the mirror clause
    # DESC LIMIT reversed back), window filtering runs before
    # the cap (orthogonal), the overflow block reports the
    # in-window full count under "total" (four keys
    # {limit,total,returned,truncated}, the R1729 usage_log
    # same-type shape - the default envelope carries no total
    # key); a malformed limit fails closed E_ET_BAD_LIMIT
    # before the window gate (the double-bad gate-order law)
    # (AC-ETL1..ETL7 pre-registered in state/queue/tech.md).
    ("ledger-eventtickets-boardlimit",
     os.path.join("ledger", "test_eventtickets_boardlimit.py"), 7),
    # R1862 event-ticket audit-board cross-month month-roll
    # fidelity example: frozen explicit-stamp true product path
    # across the Oct->Nov boundary - new-month record-time
    # landing (each row family on its own provenance stamp),
    # old-month byte preservation, immutable-row no-loss with
    # ID-set superset, default all-window read including the
    # cross-month rows (the all-window default - honest note:
    # unlike the current-month-default family), windowed
    # no_show end-of-window snapshot vs the non-surfaced
    # in-window net flow, window-x-cap-x-roll orthogonality
    # (AC-ETR1..ETR7 pre-registered in state/queue/tech.md).
    ("ledger-eventtickets-roll",
     os.path.join("ledger", "test_eventtickets_roll.py"), 7),
    # R1867 month-axis telescoping example: sold/admitted/
    # revenue are additive flow faces (october + november ==
    # full-window, the row-set partition law via the SQL
    # mirror); no_show is the end-of-window snapshot and never
    # telescopes (the R1862 world anchor - cross-month pairing);
    # admission_rate is a window-local ratio (0.5 + 1.0 !=
    # 0.75); zero-activity month windows keep the registry-
    # driven dense rows with honest zeros
    # (AC-ETT1..ETT6 pre-registered in state/queue/tech.md).
    ("ledger-eventtickets-telescope",
     os.path.join("ledger", "test_eventtickets_telescope.py"), 6),
    # R1768 developer free-trial tier face: the zero-fee trial
    # window (lifetime cap, the apidev quota-ring variant -
    # immutable call rows, COUNT face, zero mutation) + the
    # upgrade-conversion gate (cap exhaustion refuses with the
    # upgrade hint; a converted developer loses the free tier
    # fail-closed; one terminal conversion row per (dev, plan),
    # the member tier-grant structure reference) over the
    # DevKeyFace registry gate (referenced, never copied); the
    # face holds no ledger reference at all - the free tier is
    # structurally free
    # (AC-FT1..FT7 pre-registered in state/queue/explore.md).
    ("ledger-freetrial",
     os.path.join("ledger", "test_freetrial.py"), 7),
    # R1788 free-trial conversion-funnel board: plan-level
    # grant/conversion counts + derived active-trials and
    # conversion-rate, pure read-time aggregation over
    # immutable rows (zero cached counters; the conversion gate
    # is itself a conversion-row count)
    # (AC-CF1..CF7 pre-registered in state/queue/explore.md)
    ("ledger-freetrial-funnel",
     os.path.join("ledger", "test_freetrial_funnel.py"), 7),
    # R1793 free-trial funnel window parameterization: default
    # None full-window zero drift + explicit YYYY-MM month
    # window filtering granted by granted_utc and converted by
    # converted_utc (record-time columns); windowed
    # active_trials = end-of-window snapshot (grants month<=W
    # minus conversions month<=W, structurally non-negative);
    # malformed windows fail closed E_FT_BAD_ARGS
    # (AC-CFW1..CFW7 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-funnelwin",
     os.path.join("ledger", "test_freetrial_funnelwin.py"), 7),
    # R1828 free-trial calls-by-month pure read face: global
    # month-profile aggregation over immutable trial_calls rows
    # (record-time single column), window=None full-window
    # default; explicit YYYY-MM keeps that month's cell only;
    # malformed windows fail closed E_FT_BAD_ARGS
    # (AC-CBM1..CBM7 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-callmonth",
     os.path.join("ledger", "test_freetrial_callmonth.py"), 7),
    # R1829 free-trial calls-by-kind pure read face: global
    # kind-profile aggregation over immutable trial_calls rows
    # (free TEXT domain, no CHECK constraint); window=None
    # full-window default; explicit YYYY-MM filters rows by
    # record-time stamp first, then aggregates kinds over the
    # surviving rows; malformed windows fail closed
    # E_FT_BAD_ARGS; observed kinds outside the registered
    # tally domain surface and count toward total (the face
    # never hides data)
    # (AC-CBK1..CBK8 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-callkind",
     os.path.join("ledger", "test_freetrial_callkind.py"), 8),
    # R1830 free-trial calls-by-plan pure read face: global
    # plan-profile aggregation over immutable trial_calls rows
    # (structured INTEGER domain, no CHECK, no FK); window=None
    # full-window default; explicit YYYY-MM filters rows by
    # record-time stamp first, then aggregates plans over the
    # surviving rows; malformed windows fail closed
    # E_FT_BAD_ARGS; orphan plan_id rows (no trial_plans row,
    # only direct injection can produce one) surface and
    # count toward total (the face never hides data)
    # (AC-CBP1..CBP8 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-callplan",
     os.path.join("ledger", "test_freetrial_callplan.py"), 8),
    # R1831 free-trial calls-by-engine pure read face: global
    # engine-profile aggregation over immutable trial_calls rows
    # (engine_ref free TEXT domain, the engine attribution
    # stamp; a live call always carries a non-empty stamp);
    # window=None full-window default; explicit YYYY-MM filters
    # rows by record-time stamp first, then aggregates engine
    # stamps over the surviving rows; malformed windows fail
    # closed E_FT_BAD_ARGS; out-of-domain stamps (only direct
    # injection can produce one) surface and count toward
    # total (the face never hides data)
    # (AC-CBE1..CBE8 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-callengine",
     os.path.join("ledger", "test_freetrial_callengine.py"), 8),
    # R1837 free-trial calls-by-account pure read face: global
    # developer-account profile aggregation over immutable
    # trial_calls rows (dev_account observed TEXT domain, the
    # developer account stamp; the live call gate always
    # stamps an in-register usr:-shaped account - grant first,
    # then call); window=None full-window default; explicit
    # YYYY-MM filters rows by record-time stamp first, then
    # aggregates accounts over the surviving rows; malformed
    # windows fail closed E_FT_BAD_ARGS; out-of-domain account
    # stamps (history fixture accounts or non-usr:-shaped
    # stamps, only direct injection can produce them) surface
    # and count toward total (the face never hides data)
    # (AC-CBA1..CBA8 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-callaccount",
     os.path.join("ledger", "test_freetrial_callaccount.py"), 8),
    # R1842 per-grant cap-distance profile board: pure-read
    # grant x plan-cap x call-count three-face derivation over
    # trial_grants/trial_plans/trial_calls (window filters the
    # grant row set only; counts stay lifetime - the
    # count-domain-not-sliced verdict)
    ("ledger-freetrial-capusage",
     os.path.join("ledger", "test_freetrial_capusage.py"), 8),
    # R1849 cap_usage_board read cap: limit=0 sole sentinel keeps
    # the full board; positive int caps to the (dev,plan) ascending
    # tail window; overflow block reuses total as the full
    # grant-row-set count and adds {limit, returned, truncated};
    # malformed limit fails closed E_FT_BAD_LIMIT before the
    # window gate; window filter runs before the cap
    # (AC-CUL1..CUL7 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-caplimit",
     os.path.join("ledger", "test_freetrial_caplimit.py"), 7),
    # R1854 cap_usage_board month-roll fidelity example: frozen
    # clock +23d across the month boundary - new-month grants
    # land in the new window, the old-month windowed read keeps
    # its original row set (two windows never leak), the
    # surviving grant keeps LIFETIME calls_used/remaining
    # (count domain never sliced), the read cap rides along
    # (window x cap orthogonal, total = the windowed grant
    # count); zero product bytes - pin-only suite
    # (AC-CRU1..CRU7 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-caproll",
     os.path.join("ledger", "test_freetrial_caproll.py"), 7),
    # R1858 free-trial calls_by_* five-profile month-roll
    # fidelity pin: frozen-clock isolated world, every window
    # slices CALL rows by their own record-time stamp (never
    # by grant birth month), old-month window reads preserved
    # byte-identical across the roll, calls_by_month month
    # axis telescopes (sum of observed month-window totals ==
    # all-window total); zero product bytes - pin-only suite
    # (AC-CFR1..CFR7 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-callroll",
     os.path.join("ledger", "test_freetrial_callroll.py"), 7),
    # R1874 free-trial conversion_funnel_board month-roll
    # fidelity pin: frozen-clock isolated world, the cross-
    # month conversion (grant 2026-10 + conversion 2026-11)
    # reads two states in two windows (end-of-window snapshot
    # walks with the window), old-month window reads preserved
    # byte-identical across the roll, windowed rate keeps the
    # zero-grant guard; zero product bytes - pin-only suite
    # (AC-CVR1..CVR7 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-funnelroll",
     os.path.join("ledger", "test_freetrial_funnelroll.py"), 7),
    # R1880 free-trial conversion_funnel_board read cap: limit=0
    # sole default sentinel keeps the full behavior byte-identical,
    # positive int caps to the tail window (mirror SQL plan_key
    # DESC LIMIT N reversed), overflow block adds exactly four keys
    # {limit, total, returned, truncated} with total = the registry
    # row count (dense axis, window-independent), malformed limit
    # fails closed E_FT_BAD_LIMIT before the window gate
    # (AC-CVR8..CVR14 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-funnelcap",
     os.path.join("ledger", "test_freetrial_funnelcap.py"), 7),
    # R1890 free-trial conversion_funnel_board capped-window
    # read cross-restart persistence: the full four-piece
    # dependency stack (Ledger -> MeteredFace -> DevKeyFace ->
    # FreeTrialFace) closes and reopens on the same db, capped
    # windowed/default reads return byte-identical to the
    # pre-close snapshots (zero in-memory drift), new November
    # rows recompute the default capped read (zero cache)
    # while the old-month windowed capped read stays
    # byte-identical (window isolation across restart and
    # across new data), second reopen reads sequentially
    # identical; zero product bytes - pin-only suite
    # (AC-CVR15..CVR21 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-funnelpersist",
     os.path.join("ledger", "test_freetrial_funnelpersist.py"), 7),
    # R1895 freetrial cap_usage_board capped-window read
    # cross-restart persistence: four-piece stack close/reopen,
    # windowed capped reads byte-identical to pre-close
    # snapshots, November grant recomputes the default capped
    # read (zero cache) while the October windowed capped read
    # stays byte-identical, second reopen reads sequentially
    # identical; zero product bytes - pin-only suite
    # (AC-CRU8..CRU15 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-cappersist",
     os.path.join("ledger", "test_freetrial_cappersist.py"), 8),
    # R1914 freetrial five count faces (calls_by_month/by_kind/
    # by_plan/by_engine/by_account) windowed-read cross-restart
    # persistence: four-piece stack close/reopen, windowed reads
    # byte-identical to pre-close snapshots, November calls on
    # the reopened face recompute defaults while October windows
    # freeze, third instance reads sequentially identical;
    # zero product bytes - pin-only suite
    # (AC-CFP1..CFP7 pre-registered in state/queue/tech.md)
    ("ledger-freetrial-fivepersist",
     os.path.join("ledger", "test_freetrial_fivepersist.py"), 7),
    # R1777 UGC noise/review pool water-level read face: pure-read
    # derivation over payload noise flags + review-desk verdicts
    # (zero stored counters, live per call; store envelope carries
    # the standing non-advisory disclaimer)
    # (AC-NP1..NP7 pre-registered in state/queue/tech.md)
    ("ugc-pool-water", os.path.join("ugc", "test_pool_water.py"), 7),
    # R1785 UGC pool water two-snapshot delta probe: caller-held
    # snapshot vs single live levels call (change-only cells,
    # prev-only keys show as negatives)
    # (AC-DW1..DW7 pre-registered in state/queue/tech.md)
    ("ugc-pool-delta", os.path.join("ugc", "test_pool_delta.py"), 7),
    # R1794 UGC ingest window water-delta wiring: dual live snapshots
    # around ingest_lobby + last_water_delta read face
    # (AC-IW1..IW6 pre-registered in state/queue/tech.md)
    ("ugc-ingest-waterwire", os.path.join("ugc", "test_ingest_waterwire.py"), 6),
    # R1796 UGC submit_batch batch water-delta wiring: dual live
    # snapshots around the batch window + single-slot co-residency
    # with the ingest window (last completed window wins)
    # (AC-BW1..BW6 pre-registered in state/queue/tech.md)
    ("ugc-batch-water", os.path.join("ugc", "test_batch_waterwire.py"), 6),
    # R1797 UGC drain_recover recovery water-delta wiring: dual live
    # snapshots around the recovery window; three-window co-residency
    # (ingest R1794 + batch R1796 + recovery R1797), last completed
    # window wins, an empty recovery window included
    # (AC-DR1..DR6 pre-registered in state/queue/tech.md)
    ("ugc-drain-water", os.path.join("ugc", "test_drain_waterwire.py"), 6),
    # R1798 UGC submit single-text water-delta wiring: dual live
    # snapshots around the submit window; four-window co-residency
    # (ingest R1794 + batch R1796 + recovery R1797 + submit R1798),
    # last completed window wins, refused paths keep the slot
    # (AC-SU1..SU7 pre-registered in state/queue/tech.md)
    ("ugc-submit-water", os.path.join("ugc", "test_submit_waterwire.py"), 7),
    # R1799 UGC review_verdict verdict water-delta wiring: dual live
    # snapshots around the verdict window; five-window co-residency
    # (ingest R1794 + batch R1796 + recovery R1797 + submit R1798 +
    # verdict R1799), last completed window wins; the risky verdict
    # records its trace before the raise, so it completes the window
    # (pre-mutation refusals keep the slot)
    # (AC-VW1..VW7 pre-registered in state/queue/tech.md)
    ("ugc-verdict-water", os.path.join("ugc", "test_verdict_waterwire.py"), 7),
    # R1800 UGC completed-window water journal: append-only observability
    # ledger next to ugc.db (one row per completed window: kind + delta
    # envelope + ts; single writer, zero ugc.db schema touch) with the
    # journal_board pure read face - window history persists across
    # restarts where the single _last_water slot cannot
    # (AC-WJ1..WJ7 pre-registered in state/queue/tech.md)
    ("ugc-water-journal", os.path.join("ugc", "test_water_journal.py"), 7),
    # R1801 water journal kind_tally: dense per-kind completed-window
    # count aggregation (window=None full-history default; explicit
    # YYYY-MM filters on the record-time ts_utc month; R1748 \Z-anchored
    # family law, 14 bad shapes fail closed; out-of-domain observed
    # kinds stay visible - the face never hides data)
    # (AC-KT1..KT7 pre-registered in state/queue/tech.md)
    ("ugc-water-kindtally", os.path.join("ugc",
                                         "test_water_kind_tally.py"), 7),
    # R1802 water journal monthly_flow: by-month net-flow aggregation
    # (window=None whole-board default; explicit YYYY-MM single-month
    # read; month keys ascending; row keys exactly {month, windows,
    # total_delta} with signed sums; total==sum windows and
    # net_delta==sum total_delta invariants)
    # (AC-MF1..MF7 pre-registered in state/queue/tech.md)
    ("ugc-water-monthlyflow", os.path.join("ugc",
                                          "test_water_monthly_flow.py"), 7),
    # R1803 water journal journal_board month-window filter: the full
    # time-ordered row list gains an optional YYYY-M read (ts_utc
    # record-time filter, one ORDER BY clause - the in-window order is
    # the full-board order restricted to the window, zero re-sorting;
    # explicit window adds the window key, default face unchanged)
    # (AC-JB1..JB7 pre-registered in state/queue/tech.md)
    ("ugc-water-journalwin", os.path.join("ugc",
                                          "test_water_journal_window.py"), 7),
    # R1804 water journal journal_board read-cap: limit=0 keeps the
    # full-list behavior; limit>0 returns the ascending tail window of
    # N rows (mirror-SQL law: DESC/DESC LIMIT N reversed back to board
    # order, R1729 AC-UL4 family) and adds exactly {limit, returned,
    # truncated} - total reports the full filtered count so a
    # truncated board never lies; window filter composes ahead of the
    # cap; both-bad args hit the limit gate first (E_WJ_BAD_LIMIT)
    # (AC-JL1..JL7 pre-registered in state/queue/tech.md)
    ("ugc-water-journalcap", os.path.join("ugc",
                                         "test_water_journal_limit.py"), 7),
    # R1805 water journal cell_totals: cumulative per-cell net-flow
    # aggregation over the archived delta rows (window=None
    # whole-board default; explicit YYYY-MM month filter; sparse
    # union of cell keys, ascending; envelope total == SUM of the
    # total_delta column == monthly_flow net_delta; the verdicted
    # cells keep their own keys and stay out of the envelope total -
    # the R1785 composition law, AC-VW1 verdict windows land -1)
    # (AC-CT1..CT7 pre-registered in state/queue/tech.md)
    ("ugc-water-celltotals", os.path.join("ugc",
                                          "test_water_cell_totals.py"), 7),
    # R1786 member expiring-board tier/line fold: aggregation-only
    # face over the expiring_soon board (single window-derivation
    # source, R1779 law; sparse ascending keys)
    # (AC-ESD1..ESD7 pre-registered in state/queue/tech.md)
    ("member-expiring-dist", os.path.join("member",
                                         "test_expiring_dist.py"), 7),
    # R1825 apidev rotation lineage one-shot read face: the
    # R1824 lifecycle_trace successor -- rotate_in walked upward
    # plus rotate_out walked downward in one ordered chain
    # (oldest ancestor first, queried key in the middle, newest
    # descendant last), every member block locked field-equal to
    # lifecycle_trace on that member (zero drift between the two
    # faces), member blocks exposing zero foreign raw api_keys,
    # dead keys fully readable, embedded faces untouched
    # (AC-LG1..LG7 R1825 + AC-LG8..LG15 R1887 window lens +
    # AC-LG16..LG22 R1888 read cap, pre-registered in
    # state/queue/tech.md)
    ("ledger-apidev-lineage", os.path.join("ledger",
                                           "test_apidev_lineage.py"), 22),
    # R1833 apidev lineage chain-usage one-shot read face: the
    # R1825 audit_lineage successor -- per-chain-member call
    # counts for one window in a single read (chain walked the
    # audit_lineage way, cross-face zero drift pinned by the
    # suite), the prefix sum over ancestors+queried pinned equal
    # to the quota ring's ancestry-only anti-evasion effective
    # count and to key_view quota_used for the current window,
    # chain_total split into that prefix plus the descendants'
    # own rows (audit view vs enforcement face), 14 bad-window
    # forms fail-closed, historical/future month semantics on the
    # record-time window column, dead keys fully readable,
    # embedded faces untouched, month-rollover truth preservation
    # (AC-LU1..LU7 R1833 + AC-LU8 R1839 + AC-LU9..LU14 R1893
    # read-cap pre-registered in state/queue/tech.md)
    ("ledger-apidev-chainusage", os.path.join("ledger",
                                             "test_apidev_chainusage.py"),
     14),
    # R1845 apidev dev_board month-rollover re-domain fidelity:
    # the account-level no-window-param panel re-domains honestly
    # when the frozen clock crosses the month boundary (window
    # key rolls, per-key faces + both total keys honest all-zero
    # before any new call, October quota reject row
    # record-time-stamped in reject_events never penetrates the
    # new-month panel tally, old month preserved as explicit
    # window reads, November call re-computes the panel, immutable
    # rows never lost) -- the panel symmetric case closing the
    # month-roll family (AC-DBR1..DBR7 pre-registered in
    # state/queue/tech.md; zero product bytes, pin-only suite)
    ("ledger-apidev-devboard-roll", os.path.join("ledger",
                                                "test_apidev_devboard_roll.py"),
     7),
    # R1852 apidev dev_board read-cap parameter window: the
    # account-level key board gains an optional limit tail
    # parameter (limit=0 default keeps the full-board envelope
    # byte-stable for every existing consumer; limit>0 bounds the
    # keys list to the most recent limit rows -- highest key_ids,
    # tail-window slice of the ascending key_id order -- and
    # adds an overflow block limit/total/returned/truncated with
    # total = the full key-row count; the world aggregates stay
    # full-world, truncation only cuts the keys list; five bad
    # limit forms reject the dedicated E_AD_BAD_LIMIT code
    # fail-closed before any read; the capped read stays honest
    # across the month rollover, orthogonal to the R1845 roll
    # panel) -- the apidev read-cap family row after the R1729
    # usage_log precedent (AC-DBL1..DBL8 pre-registered in
    # state/queue/tech.md)
    ("ledger-apidev-devboard-limit", os.path.join("ledger",
                                                 "test_apidev_devboard_limit.py"),
     14),
    # R1863 apidev dev_board ancestry-in-explicit-window
    # anti-evasion example: the per-key quota_used carries the
    # quota ring's ancestry semantics inside EXPLICIT history
    # window reads too (the R1857 AC-DBL12 mirror used fresh
    # zero-ancestry keys, leaving this face uncovered) -- the
    # rotate successor's explicit-window quota_used includes the
    # ancestor's window rows (board == chain_usage
    # effective_upto_queried == key_view current-window three
    # faces align), the own-only SQL mirror discriminates 1 != 3,
    # ancestors never inherit descendants, the old-month explicit
    # window projection is byte-preserved across the month roll
    # (minute fields + lifetime billing stripped per the
    # clock-orthogonal / lifetime-face rulings, two first-run
    # reds on record; zero product bytes, pin-only suite)
    # (AC-ANW1..ANW7 pre-registered in state/queue/tech.md)
    ("ledger-apidev-devboard-ancestry", os.path.join(
        "ledger", "test_apidev_devboard_ancestry.py"), 7),
    # R1868 apidev key_view explicit historical window read:
    # the single-key panel gains the optional window=None tail
    # parameter -- default keeps the current-UTC-month behavior
    # byte-stable (no-arg == window=None, the 18-key envelope
    # unchanged); an explicit "YYYY-MM" month re-domains the
    # quota panel (quota_used / quota_remaining / reject_tally /
    # usage_kind_tally window-scoped, the quota counter keeping
    # the rotation-chain ancestry semantics so a rotate never
    # resets an explicit month either); the minute ring stays
    # clock-orthogonal; a historical month stays readable forever
    # and a future month is an honest all-zero panel; 14 bad
    # window forms reject the dedicated E_AD_BAD_WINDOW fail-closed
    # (panel-class code per the dev_board precedent, claim-round
    # judgment recorded) after the key gate; the R1863 AC-ANW
    # three-face interlock carries to the single-key face:
    # key_view(key, window=W) quota_used == dev_board(window=W)
    # board row == chain_usage(key, window=W) effective_upto_queried
    # in the anchor month and across the roll; the old-month
    # window projection is byte-preserved across the month roll
    # (minute fields clock-orthogonal, the AC-ANW5 premise)
    # (AC-KVW1..KVW7 pre-registered in state/queue/tech.md)
    ("ledger-apidev-keyviewwin", os.path.join(
        "ledger", "test_apidev_keyviewwin.py"), 7),
    # R1864 water journal month-roll fidelity: frozen-clock +23d
    # cross-month pin over the four window-parameter read faces
    # (journal_board/kind_tally/monthly_flow/cell_totals) - new-
    # month windows land in new-month cells on record-time stamps,
    # old-month window reads preserved byte-identical across the
    # roll, default all-window reads carry the cross-month rows,
    # month-axis telescoping per face (sum of observed month-window
    # totals == all-window total; cell_totals total ==
    # monthly_flow net_delta cross-face law), read-cap x window
    # orthogonality, immutable rows never lost
    # (AC-WMR1..WMR7 pre-registered in state/queue/tech.md)
    ("ugc-water-journalroll", os.path.join(
        "ugc", "test_water_journal_roll.py"), 7),
    # R1865 sec_batch rows_by_status/queue_counts monthly-roll
    # preservation example (AC-RQR1..AC-RQR7 pre-registered in
    # state/queue/tech.md): new-month degraded rows land in the
    # new-month window via the real product path, old-month window
    # reads preserved byte-identical, immutable rows never lost, and
    # the cross-month drain keeps window attribution on the LANDING
    # month (drain writes status + ts_drained only; ts_drained is the
    # drain month while the row still reads under its landing-month
    # window - R1860 AC-SB21 law enforced as the roll example)
    ("ugc-sec-batch-rowsroll", os.path.join(
        "ugc", "test_sec_batch_rowsroll.py"), 7),
    # R1896 apidev audit_lineage capped-windowed read
    # restart-persistence example window (the R1891 seed): the
    # three-piece stack (Ledger -> MeteredFace -> DevKeyFace)
    # closes fully and reopens on the same db path and config --
    # the October capped-windowed lineage envelope (window echo +
    # overflow block) replays byte-identical from the fresh
    # instance (zero in-memory drift in the derived face), a
    # November revoke on an isolated lone key recalculates the
    # default capped read (zero cache) while the October windowed
    # chain reads stay byte-frozen (key_events rows are
    # record-time immutable; the injected key lives outside the
    # October chain's key domain per the claim ruling), and a
    # third instance replays the post-injection state
    # byte-identically (two-instance sequential reads)
    # (AC-LG23..AC-LG29 pre-registered in state/queue/tech.md)
    ("ledger-apidev-lineagepersist", os.path.join(
        "ledger", "test_apidev_lineagepersist.py"), 7),
    # R1897 apidev chain_usage capped-windowed read
    # restart-persistence example window (the R1893 seed): the
    # three-piece stack (Ledger -> MeteredFace -> DevKeyFace)
    # closes fully and reopens on the same db path and config --
    # the October capped-windowed usage envelope (window echo +
    # overflow block) replays byte-identical from the fresh
    # instance (zero in-memory drift in the derived face), two
    # November calls on the live chain-tail key C via the real
    # product path recalculate the default capped read (zero
    # cache) while the October windowed reads stay byte-frozen
    # (api_calls rows are record-time immutable; the injection
    # lands on the very key whose October capped read is pinned
    # -- a stronger hijack face than the R1896 isolated-key
    # injection per the claim ruling), and a third instance
    # replays the post-injection state byte-identically
    # (two-instance sequential reads)
    # (AC-LU15..AC-LU21 pre-registered in state/queue/tech.md)
    ("ledger-apidev-chainusagepersist", os.path.join(
        "ledger", "test_apidev_chainusagepersist.py"), 7),
    # R1902 apidev dev_board capped-windowed read
    # restart-persistence example window (the R1896 seed): the
    # three-piece stack (Ledger -> MeteredFace -> DevKeyFace)
    # closes fully in reverse dependency order and reopens on
    # the same db path and config bytes -- the October
    # windowed capped envelope (window re-domained panel x cap
    # tail-slice, window echo + overflow block, world
    # aggregates staying full-world under truncation) replays
    # byte-identical from the fresh instance (zero in-memory
    # drift in the derived face), two November calls on
    # chain-c -- the very key the October capped read pins in
    # its tail slice -- recalculate the default capped read via
    # the real product path (zero cache) while the October
    # windowed reads stay window-frozen under the window-scoped
    # projection (api_calls rows are record-time immutable; the
    # clock-following minute fields and the lifetime billing
    # block are stripped per the R1863 AC-DBL13 rulings for the
    # cross-clock face; the pure-restart face compares the FULL
    # envelope), and a third instance replays the
    # post-injection state byte-identically (two-instance
    # sequential reads)
    # (AC-DBL15..AC-DBL21 pre-registered in
    # state/queue/tech.md)
    ("ledger-apidev-devboardpersist", os.path.join(
        "ledger", "test_apidev_devboardpersist.py"), 7),
    # R1898 eventtickets event_audit_board capped-windowed read
    # restart-persistence example window (the R1894 seed): the
    # two-piece stack (Ledger -> EventTicketFace) closes fully
    # in reverse dependency order and reopens on the same db
    # path and config bytes -- the October capped-windowed
    # board envelope (window echo + overflow block) replays
    # byte-identical from the fresh instance (zero in-memory
    # drift in the derived face), a November purchase plus a
    # November check-in on the live tail-slice session delta
    # via the real product path recalculate the default board
    # and the default capped read (zero cache) while the
    # October windowed reads stay byte-frozen (purchase and
    # check-in rows are record-time immutable; the injection
    # lands inside the very tail slice the October capped read
    # pins -- a stronger double-hijack face than the R1896
    # isolated-key injection per the claim ruling), and a third
    # instance replays the post-injection state
    # byte-identically (two-instance sequential reads)
    # (AC-EAW8..AC-EAW14 pre-registered in
    # state/queue/tech.md)
    ("ledger-eventtickets-boardpersist", os.path.join(
        "ledger", "test_eventtickets_boardpersist.py"), 7),
    # R1930: eventtickets session_board/attendees/active_sessions
    # three read-face family derivation purity across an instance
    # restart (seed = the R1771/R1926 tech-queue claim row; the
    # R1898 boardpersist seat covers event_audit_board only -
    # the three session/check-in boards were zero-registered for
    # the restart face). Two-piece stack close -> reopen same
    # db/config replays the ten pre-close board reads
    # byte-identical; a November purchase + check-in on the live
    # gala session plus a fresh newmo registration recompute the
    # touched boards (zero cache) while untouched boards and
    # non-covering schedule windows stay byte-frozen; a third
    # instance replays the post-injection state byte-identically
    # (AC-SBP1..AC-SBP7 pre-registered in
    # state/queue/tech.md)
    ("ledger-eventtickets-sessionpersist", os.path.join(
        "ledger", "test_eventtickets_sessionpersist.py"), 7),
    # R1900: member expiring_soon board + distribution fold
    # read-face derivation purity across an instance restart
    # (seed = the R1899 tech-queue claim row; AC-ES1..ES7 R1774
    # window semantics + AC-ESD1..ESD7 R1786 fold semantics in
    # ce, the cross-instance restart example was zero-registered;
    # MemberStore close-reopen on the same db/cfg/pay replays the
    # frozen-as_of snapshot quartet byte-identically, the
    # same-grant re-activation stays idempotent (source_grant_id
    # db-backed dedup), a new true-path activation recomputes the
    # board (zero cache) and out-of-window rows never echo)
    # (AC-ES8..AC-ES14 pre-registered in
    # state/queue/tech.md)
    ("member-expiring-soon-persist", os.path.join(
        "member", "test_expiring_soon_persist.py"), 7),
    # R1903 apidev usage_log capped-windowed read
    # restart-persistence example window (the R1897 seed): the
    # three-piece stack (Ledger -> MeteredFace -> DevKeyFace)
    # closes fully in reverse dependency order and reopens on
    # the same db path and config bytes -- the October windowed
    # capped envelope (window echo + overflow block over the
    # immutable five-key call rows) replays byte-identical
    # from the fresh instance (zero in-memory drift), two
    # November calls on chain-b -- the very key whose October
    # capped-windowed read is pinned in its tail slice --
    # recalculate the default capped and default bare reads
    # via the real product path (zero cache) while the October
    # windowed reads stay FULL-envelope byte-frozen (api_calls
    # rows are record-time immutable and the envelope carries
    # zero clock-following fields, so the claim ruling-3
    # full-envelope face needs no projection), and a third
    # instance replays the post-injection state
    # byte-identically (two-instance sequential reads)
    # (AC-UW9..AC-UW15 pre-registered in
    # state/queue/tech.md)
    ("ledger-apidev-usagelogpersist", os.path.join(
        "ledger", "test_apidev_usagelogpersist.py"), 7),
    # R1905 water journal journal_board cap-window combined read
    # restart-persistence example window (the R1900 seed): the
    # single-writer face closes and a fresh instance reopens on
    # the same db path and disclaimer -- the October capped-
    # combined read (window echo + overflow block + ascending
    # tail slice == mirror-SQL rows) replays byte-identical
    # from the fresh instance (zero in-memory drift in the
    # derived face), frozen-clock November windows land via the
    # real record() path and recompute the default and
    # default-cap reads zero-cache while the October window
    # reads stay byte-frozen (record-time rows immutable), and
    # a third instance replays the post-injection state
    # byte-identically (two-instance sequential reads)
    # (AC-JL8..AC-JL14 pre-registered in
    # state/queue/tech.md)
    ("ugc-water-journalboardpersist", os.path.join(
        "ugc", "test_water_journal_boardpersist.py"), 7),
    # R1910 water journal three-sister read faces (kind_tally /
    # monthly_flow / cell_totals) windowed-read restart-persistence
    # example window (the R1905 seed): the three aggregation
    # faces close and a fresh instance reopens on the same db --
    # each sister's three read shapes (default / October explicit
    # window / empty-month honest-empty) replay byte-identical to
    # the pre-close snapshots (zero in-memory drift), frozen-clock
    # November windows land via the real record() path on the
    # fresh instance and recompute the default reads zero-cache
    # (cross-face laws re-verified on the new set) while the
    # October window reads stay byte-frozen (record-time rows
    # immutable), and a third instance replays the post-injection
    # state byte-identically (two-instance sequential reads)
    # (AC-KT8..KT10 / AC-MF8..MF10 / AC-CT8..CT10 /
    # AC-MW6..MW8 pre-registered in state/queue/tech.md)
    ("ugc-water-sisterpersist", os.path.join(
        "ugc", "test_water_journal_sisterpersist.py"), 12),
    # R1907 apidev key_view windowed panel read restart-persistence
    # example window (the R1902 seed): the three-piece stack
    # (Ledger -> MeteredFace -> DevKeyFace) closes fully in
    # reverse dependency order and reopens on the same db path
    # and config bytes -- the October explicit-window 18-key
    # panel (window echo + ancestry quota counter + exact-key
    # reject/usage tallies + lifecycle status) replays
    # byte-identical from the fresh instance while the clock
    # stands still (zero in-memory drift, full-envelope
    # comparable because the two minute-ring fields are frozen
    # too), two November calls on roll-b -- the very key whose
    # October panel is pinned -- recalculate the default read via
    # the real product path (zero cache) while the October
    # windowed read stays byte-frozen under the banded projection
    # (the two clock-following minute fields stripped; api_calls
    # rows are record-time immutable so the old window never
    # permeates), and a third instance replays the
    # post-injection state byte-identically (two-instance
    # sequential reads)
    # (AC-KVW8..AC-KVW14 pre-registered in
    # state/queue/tech.md)
    ("ledger-apidev-keyviewpersist", os.path.join(
        "ledger", "test_apidev_keyviewpersist.py"), 7),
    # R1908 apidev reject_tally windowed read cross-restart
    # persistence: three-piece close/reopen replays the October
    # windowed diagnostic aggregate (window echo + by_reason
    # GROUP BY + total over immutable key-attributed reject
    # rows) byte-for-byte; one November disabled-kind reject on
    # the pinned key (ancestry-inclusive cap-3 dual-reject world)
    # recalculates the clock-following default read (zero cache)
    # while the October windowed read stays byte-frozen; third-
    # instance identity; pure-read law + hygiene
    # (AC-RJW8..AC-RJW14 pre-registered in state/queue/tech.md)
    ("ledger-apidev-rejecttallpersist", os.path.join(
        "ledger", "test_apidev_rejecttallpersist.py"), 7),    # R1909 apidev lifecycle_trace windowed read cross-restart
    # persistence suite: the pinned active middle key (one real
    # October rotate_in row) plus a lone terminal-revoked key;
    # full-envelope byte-replay across the three-piece close/reopen,
    # one November rotation on the pinned key recalculates the
    # default full-trail read zero-cache while the October windowed
    # read freezes at the trail block (full-derived key facts
    # re-derive, the R1875 window-lens law), lone-e keeps the
    # full-envelope freeze, third-instance identity; pure-read
    # law + hygiene (AC-TRW8..AC-TRW14 pre-registered in
    # state/queue/tech.md)
    ("ledger-apidev-lifecycletracepersist", os.path.join(
        "ledger", "test_apidev_lifecycletracepersist.py"), 7),
    # R1911 apidev usage_kind_tally windowed read cross-restart
    # persistence suite: October mixed-kind six-call anchor on
    # the rotated chain-b (exact-key attribution; the rotated_out
    # chain-a read face stays open), full-envelope byte-replay
    # across the three-piece close/reopen, two November calls on
    # the pinned key recalculate the clock-following default read
    # zero-cache while the October explicit-window read stays
    # byte-frozen; future-window honest empty; third-instance
    # identity; pure-read law + hygiene (AC-UKP1..AC-UKP7
    # pre-registered in state/queue/tech.md)
    ("ledger-apidev-usagekindpersist", os.path.join(
        "ledger", "test_apidev_usagekindpersist.py"), 7),
    # R1912 member balance_face entitlement-balance panel read-face
    # restart-persistence suite (the R1907 seed): MemberStore
    # close-reopen on the same db/cfg/pay replays the five-avatar
    # panel snapshots byte-identically (full envelope: zero
    # clock-following fields, zero window params, no projection
    # band), the same-grant re-activation stays idempotent
    # (source_grant_id db-backed dedup), one new true-path
    # activation (EP-D) plus one new consumption (EP-A) recompute
    # their panels zero-cache while sibling avatars stay
    # byte-frozen, and a third instance replays the post-new-data
    # state byte-identically (two-instance sequential reads);
    # honest product-path note: the EP-B renewal stacking world
    # rides the granted->closed refund edge because
    # compute_order_id buckets on the closed order count
    # (AC-BFP1..AC-BFP7 pre-registered in
    # state/queue/tech.md)
    ("member-balanceface-persist", os.path.join(
        "member", "test_balance_face_persist.py"), 7),
    # R1916 privileges_for/has_privilege privilege read faces
    # cross-restart persistence suite (the R1912 seed): a fresh
    # MemberStore on the same db/cfg/pay dock re-derives the same
    # privilege envelopes byte-identically, the rejection family
    # fires identically, a new true-path activation recomputes
    # zero-cache while siblings stay byte-frozen, and a new
    # consumption moves zero privilege bytes (the
    # balance-invariance pin)
    # (AC-PRP1..AC-PRP7 pre-registered in
    # state/queue/tech.md)
    ("member-privileges-persist", os.path.join(
        "member", "test_privileges_persist.py"), 7),
    # R1913 drain_recover recovery-window water read faces
    # cross-restart persistence suite (the R1908 seed): the full
    # pipeline stack (store + batch + journal) closes and a fresh
    # UGCPipeline reopens on the same config bytes and db path --
    # the October explicit-window board read and the default
    # whole-board read replay byte-identically to the pre-close
    # snapshots, the store levels envelope replays byte-identically
    # while the fresh instance's single-slot last_water_delta()
    # reads an honest None (the journal is the history carrier),
    # NEW degraded rows queued on the restarted instance land one
    # November drain window through the REAL drain_recover()
    # product path which recomputes the default read zero-cache
    # while the October window read stays byte-frozen (record-
    # time rows immutable, zero penetration), and a third
    # instance replays the post-injection state byte-identically
    # (double-restart x new-data no drift)
    # (AC-DR7..AC-DR13 pre-registered in state/queue/tech.md)
    ("ugc-drain-waterpersist", os.path.join(
        "ugc", "test_drain_waterpersist.py"), 7),
    # R1929 pool-water read-face family cross-restart persistence
    # suite (the R1926 reseed claimed after the former queue head
    # was duplicate-closed): the seed's named carrier is the
    # STORE-level restart - UGCStore close -> new UGCStore over
    # the same ugc.db (R1913 AC-DR9 pinned only the levels
    # envelope across a full pipeline-stack restart in the drain
    # world). Both faces pin: the reopened levels read and the
    # delta(caller-held pre-close snapshot) re-derive
    # byte-identically (steady {} / total_delta 0), NEW noise +
    # gray + verdict flows through the real same-db pipeline
    # recompute both faces zero-cache with the change-only delta
    # semantics enforced across the restart (net-zero suspended
    # cell omitted), and a second restart's third instance
    # replays the post-flow state byte-identically on sequential
    # double reads; pure-read law + manual-SQL cross +
    # store.py sha256 double-proof (suite-only round)
    # (AC-PWP1..AC-PWP7 pre-registered in state/queue/tech.md)
    ("ugc-pool-waterpersist", os.path.join(
        "ugc", "test_pool_waterpersist.py"), 7),
    # R1917 review-desk read faces (pool_query + chronicle_query)
    # cross-restart persistence suite (the R1913 seed): a fresh
    # UGCPipeline on the same config bytes and db path re-derives
    # the pool envelope (pooled + drafted bodies with the rule-
    # template draft json), the line-filtered pool reads and the
    # city-chronicle envelope byte-identically to the pre-close
    # snapshots; NEW submissions on the restarted instance (one
    # standing draft + one small-idea adopt through the real
    # submit->draft->final_review->final_decide path) recompute the
    # whole pool and chronicle zero-cache while untouched lines and
    # pre-existing rows stay byte-frozen; the honest empty line
    # filter and the states= parameter face are pinned; a third
    # instance replays the post-injection state byte-identically
    # (double-restart x new-data no drift)
    # (AC-RDP1..AC-RDP7 pre-registered in state/queue/tech.md)
    ("ugc-reviewdesk-persist", os.path.join(
        "ugc", "test_reviewdesk_persist.py"), 7),
    # R1918 member birth_cert_face read-face derivation
    # purity across an instance restart (the R1915 seed):
    # the permanent entrance qualification face (the
    # pay.grants_for live-grant judgement + the
    # member_audit birth marker) replays byte-identically
    # from a fresh MemberStore on the same db/cfg/pay dock
    # (six faces: five avatar shapes + the blank probe),
    # a new true-path grant recomputes zero-cache while
    # MIN(granted_utc) keeps the historical anchor, a
    # refund flips the live judgement but preserves
    # history and the activation marker (R1721 semantics
    # across the restart boundary), and the first-paid-
    # activation marker stamps across the restart boundary
    # with idempotent re-activation stability
    # (AC-BCP1..AC-BCP7 pre-registered in
    # state/queue/tech.md)
    ("member-birthcert-persist", os.path.join(
        "member", "test_birthcert_persist.py"), 7),
    # R1919: member expiring_distribution fold read-face
    # derivation purity across an instance restart - default-
    # read restoration, second-order window membership, numeric
    # key-order evidence (AC-ESD8..AC-ESD14 pre-registered in
    # state/queue/tech.md; suite-only round, zero product
    # change)
    ("member-expiring-dist-persist", os.path.join(
        "member", "test_expiring_dist_persist.py"), 7),
    # R1920 UGC export three-outflow faces: same-instance re-export
    # determinism + chronicle-step migration idempotency (rejected->
    # chronicled exactly once) + file-byte persistence across the
    # full pipeline-stack restart (feed per-line / chronicle /
    # hot_index; the tie law = the stable sort keeps the
    # items_in_states ts-ascending order inside equal-score
    # segments; November new data recomputes hot zero-cache while
    # the untouched line feeds and the record-time rows stay
    # byte-frozen; a third instance replays byte-identically)
    # (AC-EXP1..AC-EXP7 pre-registered in state/queue/tech.md;
    # suite-only round, zero product change)
    ("ugc-export-persist", os.path.join(
        "ugc", "test_export_persist.py"), 7),
    # R1925 ledger showcase read faces (showcase_view /
    # chronicle / chronicle_tour) cross-restart persistence
    # example (the R1921 reseeded queue head, claimed after the
    # R1920 lobby room_message_board row closed as an in-book
    # duplicate): pre-close eight-shape snapshot == post-reopen
    # read byte-identical across the full-stack close/rebuild;
    # post-restart place/retract recomputes zero-cache with
    # event_id continuity and tour stop renumbering; retract-
    # then-re-place chain + unknown-showcase fail-closed gates
    # survive the restart; a third instance replays the final
    # state byte-identically while october anchor events stay
    # frozen (AC-SHVP1..AC-SHVP7 pre-registered in
    # state/queue/tech.md; suite-only round, zero product change)
    ("ledger-showcaseview-persist", os.path.join(
        "ledger", "test_showcase_persist.py"), 7),
    # R1931 collectibles cross-restart persistence window: the
    # collectibles seat of the R1742 family (curation regpersist
    # R1926 + civic persist R1927 in-book, this seat was absent);
    # close -> reopen byte-identical read replay, post-restart
    # continuation (numbering counter, sold-out cap, spend tx
    # binding), UNIQUE gate survival, cap-lock authority over a
    # divergent cap argument, third instance stability
    # (AC-CLP1..AC-CLP7 pre-registered in state/queue/tech.md;
    # suite-only round, zero product change)
    ("ledger-collectibles-persist", os.path.join(
        "ledger", "test_collectibles_persist.py"), 7),
    # R1933 liveroom risk-control read-face family cross-restart
    # persistence window (persist-family seat, R1886 lineage):
    # two-piece stack close -> same-db reopen replays the nine read
    # faces (funnel/transcript/conversion_ledger x closed/open/empty
    # sessions) byte-for-byte, the risk-control law survives the
    # restart (closed-session writers, dup window, anonymous and
    # unknown refusals, zero side effects), post-restart real-path
    # injection recomputes the open-session faces while the closed
    # and empty sessions stay byte-frozen, third instance keeps the
    # guarantee (AC-LRP1..LRP7 pre-registered in state/queue/tech.md;
    # suite-only round, zero product change).
    ("liveroom-persist", os.path.join(
        "liveroom", "test_liveroom_persist.py"), 7),
    # R1934 tourstate cross-process re-derivation window (persist-
    # family seat, R1886 lineage; suite-only round - zero product
    # change). tourstate is a pure stateless prep face (zero sqlite,
    # zero file substrate), so the restart carrier is a fresh
    # interpreter subprocess: both legs re-derive byte-identical
    # across sequential cold processes, tamper and bad-input law
    # survive the process boundary, module state zero-drift
    # (AC-TSP1..TSP7 pre-registered in state/queue/tech.md).
    ("tourstate-persist", os.path.join(
        "tourstate", "test_tourstate_persist.py"), 7),
    # R1935 datasub cross-restart persistence window (persist-family
    # seat, R1886 lineage; suite-only round - zero product change):
    # two-piece close -> same-db reopen replays the nine read faces
    # (bundle/view x2/subscription_view x4/reconcile x2) plus four
    # balances byte-for-byte, the pre-spend gate family survives the
    # restart (dup window, dup ref, dup delivery ref, not-subscribed,
    # bad window, register conflict + idempotence) with zero row/
    # balance drift, post-restart real-path continuation recomputes
    # the derived counts while the descriptor bundle and untouched
    # account faces stay byte-frozen, zero cross-dataset permeation,
    # third instance stability (AC-DSP1..DSP7 pre-registered in
    # state/queue/tech.md).
    ("ledger-datasub-persist", os.path.join(
        "ledger", "test_datasub_persist.py"), 7),
    # R1982 dataset subscription coverage board: registry-keyed
    # pure-read derived board (distinct-household subscribers,
    # subscription rows, delivery counts; three-key deterministic
    # order; AC-CVB1..CVB7 pre-registered in state/queue/
    # explore.md).
    ("ledger-datasub-coverage", os.path.join(
        "ledger", "test_datasub_coverage.py"), 7),
    ("ledger-devshare-persist", os.path.join(
        "ledger", "test_devshare_persist.py"), 7),
    # R1946 apimarket persist seat of the R1886 family: four-piece
    # full-chain restart (am/dk/metered/led), byte-identical read
    # replay across board/view/ratings/sales + balances, ten
    # restart-surviving gate probes, post-restart continuation with
    # a fresh bound spend/share pair, frozen immutable rows + dup
    # gates, pure-read law, third instance stability (AC-AMP1..AMP7
    # pre-registered in state/queue/tech.md).
    ("ledger-apimarket-persist", os.path.join(
        "ledger", "test_apimarket_persist.py"), 7),
    # R1978 developer sales board: developer-level sales/revenue
    # aggregation read face dev_sales_board() - row-set authority
    # = distinct listing dev_account (listed-but-unsold developer
    # stays visible with an honest zero row; zero-listing accounts
    # never appear), six-key row set with per-row gross == dev +
    # platform conservation (integer split law), deterministic
    # order dev_revenue DESC / purchase_count DESC / dev_account
    # ASC, api_sales cross-derivation, pure-read law, empty-market
    # honest [] (AC-AMB1..AMB7 pre-registered in the R1978
    # explore-queue claim row).
    ("ledger-apimarket-devboard", os.path.join(
        "ledger", "test_apimarket_devboard.py"), 7),
    # R2006 developer sales board persist seat of the R1886
    # family: full-stack am->dk->metered->led close + same
    # db/cfg rebuild, board byte-identical across two
    # restarts, post-restart purchase / new-listing zero-cache
    # continuation, gate family identical codes with zero
    # side effects, pure-read law + product sha double-proof
    # (AC-AMBP1..AMBP7 pre-registered in the R2006
    # explore-queue claim row).
    ("ledger-apimarket-devsalespersist", os.path.join(
        "ledger", "test_apimarket_devsalespersist.py"), 7),
    # R2022 developer sales board month-window read seat of the
    # windowed-read family: additive window param with default
    # zero drift, strict YYYY-MM gate before any read (dedicated
    # E_AM_BAD_WINDOW), record-time dual-family slicing
    # (listing_count by listed_utc prefix, purchase aggregates
    # by purchased_utc prefix), dense ever-listed zero rows in
    # out months, honest [] on a zero-listing market, pure
    # additivity full == SEP + OCT, pure-read law
    # (AC-AMW1..AMW7 pre-registered in the R2022
    # explore-queue claim row).
    ("ledger-apimarket-devboardwindow", os.path.join(
        "ledger", "test_apimarket_devboardwindow.py"), 7),
    # apimarket dev_sales_board month-window cross-restart
    # persist window (R2023): pre-close pinning of the default /
    # SEP / OCT window boards + record-time separation probe,
    # full-stack restart byte-identical reads, post-restart NOV
    # continuation with frozen SEP / OCT boards and zero-cache
    # NOV / default recompute, bad-window gate family identical
    # codes on all three instances, append-only frozen row
    # prefixes + per-purchase ledger tx provenance, third
    # instance stability (AC-AMWP1..AMWP7 pre-registered in
    # the R2023 explore-queue claim row).
    ("ledger-apimarket-devboardmonthpersist", os.path.join(
        "ledger", "test_apimarket_devboardmonthpersist.py"), 7),
    # apimarket dev_sales_board zero-listing boundary world
    # cross-restart persist window (R2024): boundary isolates
    # the listing axis only (ledger + devkeys populated,
    # apimarket three tables zero rows), honest empty envelope
    # pinned, write-side gate family (off-register publish,
    # content gate hit, zero price, unknown listing purchase)
    # rejects before any read with zero side effects on the
    # empty data face, full-stack restart byte-identical empty
    # board, post-restart first listing honest-zero dense join
    # with zero phantoms, first purchase zero-cache recompute
    # with per-purchase spend/share tx provenance into the
    # ledger_tx id set, third instance stability
    # (AC-AMZB1..AMZB7 pre-registered in the R2024
    # explore-queue claim row).
    ("ledger-apimarket-devboardboundary", os.path.join(
        "ledger", "test_apimarket_devboardboundarypersist.py"), 7),
    # apimarket dev_sales_board zero-listing boundary GATE family
    # across restart instances (R2065 explore-queue claim row).
    ("ledger-apimarket-devboardgatepersist", os.path.join(
        "ledger", "test_apimarket_devboardgatepersist.py"), 8),
    # apimarket dev_sales_board month-window zero-listing
    # boundary cross-restart persist window (R2045): the
    # zero-listing boundary world (R2024 posture - listing
    # axis empty, ledger + devkeys populated) pinned on the
    # month-window read family (default + SEP / OCT / NOV /
    # 2099-01 honest empty envelopes with echo keys), the
    # fourteen bad-window gate family rejecting before any
    # read on the empty data face, full-stack restart
    # byte-identical, post-restart first listing dense
    # window-face join (record month carries listing_count,
    # every other month keeps the honest dense zero row),
    # first purchase NOV-window zero-cache recompute with the
    # OCT listing family byte-frozen (record-time dual-family
    # law) and spend/share tx provenance, third instance
    # stability with identical gate codes
    # (AC-AMWZB1..AMWZB7 pre-registered in the R2045
    # explore-queue claim row).
    ("ledger-apimarket-devboardmonthboundary", os.path.join(
        "ledger", "test_apimarket_devboardmonthboundarypersist.py"), 7),
    # apimarket dev_sales_board three-month purchase straddle
    # cross-restart persist window (R2073): the loaded world
    # (OCT listing + NOV first purchase grown by a DEC third
    # month on both an OCT listing and a NOV listing) pinned on
    # the exact boundary-second law (month-end 23:59:59Z and
    # next-month 00:00:00Z land on opposite sides, each counted
    # exactly once), three-window zero-permeation (earlier
    # window snapshots stay byte-frozen while later months
    # accumulate), the DEC window showing purchase aggregates on
    # zero listing_count rows, three-month conservation
    # (OCT + NOV + DEC == lifetime, per developer and total,
    # purchase ids partitioned), the dense ever-listed row set
    # on every window, three-instance restart stability and the
    # fourteen-form bad-window gate family on the loaded world
    # (AC-AMSTR1..AMSTR7 pre-registered in the R2073
    # explore-queue claim row).
    ("ledger-apimarket-devboardmonthstraddle", os.path.join(
        "ledger", "test_apimarket_devboardmonth_straddlepersist.py"), 7),
    # apimarket rating aggregate precision and gate-order window
    # (R2077): the AC-AM5 single-rating seat grown into the
    # aggregate surface - count/float-average/rater-order pinned
    # across api_view, api_board and api_ratings; purchaser-only
    # plus append-only immutability (repeat rejected, first value
    # preserved); the bad-args gate family and its order (account
    # gate before star gate, star gate before the listing lookup
    # so an unknown listing with bad stars answers BAD_STARS);
    # aggregate arithmetic exactness (4 raters 3.75, 7 raters
    # 30/7 by float repr, single rater float(stars), zero-rater
    # listing 0.0/0); cross-listing zero permeation; cross-restart
    # byte identity of the five read faces; the pure-read law and
    # zero token movement (the rating face never touches the
    # ledger) (AC-AMRT1..AC-AMRT8 pre-registered in the R2077
    # explore-queue claim row).
    ("ledger-apimarket-ratingagg", os.path.join(
        "ledger", "test_apimarket_ratingagg.py"), 8),
    # R2078 explore-queue self-seeded and self-claimed row: the
    # apimarket listing retirement (delist) door the face never had
    # - one append-only delisting row per listing with a seven-key
    # envelope; the ownership gate; the repeat-delist refusal that
    # never rewrites the first stamp; the bad-args gate family and
    # its order (account shape, then listing shape/existence, then
    # ownership - an unknown listing probed by a non-owner answers
    # UNKNOWN_LISTING); purchase fail-closed on a retired listing
    # with the delist gate preceding the self-buy gate while a live
    # listing stays purchasable; the read-face semantics (additive
    # delisted pair with every historical aggregate unchanged, the
    # board excluding retired rows, ratings/sales history still
    # answering, developer board keeping listing-side row
    # authority); two full-stack restarts; zero token movement from
    # the retirement batch (only the live purchase's spend+share
    # pair lands); hygiene, criteria count
    # (AC-AMD1..AC-AMD8 pre-registered in the R2078 explore-queue
    # claim row).
    ("ledger-apimarket-delist", os.path.join(
        "ledger", "test_apimarket_delist.py"), 8),
    # R2079 explore-queue self-seeded and self-claimed row: the
    # apimarket listing price-revision (repricing) door - one
    # append-only revision row per call with a nine-key envelope,
    # the base price preserved and the newest revision live; the
    # pinned gate order (account shape, listing shape/existence,
    # ownership, retired state, price shape, unchanged state); the
    # same-price refusal with zero rows while a revise-back is
    # legal; purchase charged at the current price with the integer
    # split law intact and older purchase rows keeping their
    # price_paid; retirement interaction (repricing refused,
    # history readable, board exclusion unchanged); the
    # api_price_history read face, the api_view additive pair and
    # per-listing isolation; cross-restart byte identity and zero
    # token movement across the revision batch; hygiene, criteria
    # count (AC-AMPR1..AC-AMPR8 pre-registered in the R2079
    # explore-queue claim row).
    ("ledger-apimarket-pricerev", os.path.join(
        "ledger", "test_apimarket_pricerev.py"), 8),
    # R2081 explore-queue self-seeded and self-claimed row: the
    # buyer-side purchase library face (api_library) the market
    # never had - one five-key envelope with fourteen-key rows,
    # purchase_count/total_spent derived from the rows, strict
    # buyer isolation (developer account carries no self-purchase
    # rows, prefix-valid account with no purchases gets an honest
    # empty library), retired listings staying readable with their
    # delist stamp, price_paid vs current_price separation, the
    # buyer's own my_rating only, the account gate fail-closed
    # before any read, the pure-read law (zero row mutations, zero
    # token movement) and cross-restart byte identity; criteria
    # count (AC-AML1..AC-AML8 pre-registered in the R2081
    # explore-queue claim row).
    ("ledger-apimarket-buyerlibrary", os.path.join(
        "ledger", "test_apimarket_library.py"), 8),
    # R2082 market discovery seat: the keyword axis (title OR
    # listing_key only, case-insensitive), the seller axis, the
    # price band applied to the current asking price, the
    # retirement switch, the pinned gate family and gate order,
    # the ordering law (price ASC then listing_id), the pure-read
    # law and cross-restart byte identity (AC-AMSQ1..AMSQ8
    # pre-registered in the R2082 explore-queue claim row).
    ("ledger-apimarket-search", os.path.join(
        "ledger", "test_apimarket_search.py"), 8),
    # R2084 discovery paging seat: the optional limit/offset axis on
    # api_search with the backward-compatibility law (no paging
    # parameters => the R2082 envelope byte-identical), page
    # stitching conservation, the boundary tie-break, bound
    # clamping (limit == total, limit > total, offset at/past the
    # end, tail crossing), the fail-closed limit/offset gate family
    # and its order after the account and price-band gates, totals
    # derived from the filtered set, the pure-read law and
    # cross-restart byte identity (AC-AMPG1..AC-AMPG8
    # pre-registered in the R2084 explore-queue claim row).
    ("ledger-apimarket-searchpaging", os.path.join(
        "ledger", "test_apimarket_searchpage.py"), 8),
    # R2098 discovery sort seat: api_search gained the five-token
    # order axis (price_desc / rating / sales / newest plus the
    # price_asc alias) on top of the R2082 discovery door and the
    # R2084 paging axis, with the legacy contract byte-identical
    # (AC-AMSR1..AC-AMSR8 pre-registered in the R2098 claim row).
    ("ledger-apimarket-searchsort", os.path.join(
        "ledger", "test_apimarket_searchsort.py"), 8),
    # R2142 discovery availability seat: api_search gained the
    # bool-only in_stock axis (buyable rows / sold-out rows) read
    # through the one scarcity seam, with the legacy contract
    # byte-identical when unfiltered, the pinned gate order and
    # partition law against api_supply (AC-AMAV1..AC-AMAV8
    # pre-registered in the R2142 explore-queue claim row).
    ("ledger-apimarket-searchstock", os.path.join(
        "ledger", "test_apimarket_searchstock.py"), 8),
    # R2143 seller reply-revision seat: revise_reply +
    # api_reply_history + apimarket_reply_revisions, the last
    # write-once axis on the trust face to gain a remedy door
    # (AC-AMRY1..AC-AMRY8 pre-registered in the R2143
    # explore-queue claim row BEFORE this suite existed).
    ("ledger-apimarket-replyrev", os.path.join(
        "ledger", "test_apimarket_replyrev.py"), 8),
    # R2144 competitive-position seat: api_listing_position, the
    # seller's standing inside its own category bucket on the three
    # buyer axes (asking price, net sales, effective rating), with
    # the bucket slice returned so the rank is auditable
    # (AC-AMPOS1..AC-AMPOS8 pre-registered in the R2144
    # explore-queue claim row BEFORE this suite existed).
    ("ledger-apimarket-listingposition", os.path.join(
        "ledger", "test_apimarket_listingposition.py"), 8),
    # R2148 nearest-neighbour seat: api_similar_listings, the
    # discovery door that answers "what else is like this one"
    # without making the caller restate its category and price band,
    # ordered by a pinned total order on price distance so the
    # neighbour set is auditable (AC-AMSI1..AC-AMSI8 pre-registered
    # in the R2148 explore-queue claim row BEFORE this suite existed).
    ("ledger-apimarket-similar", os.path.join(
        "ledger", "test_apimarket_similar.py"), 8),
    # R2085 seller-profile seat: the public dev_profile read face
    # with the thirteen-key envelope and nine-key rows, the
    # partition law (listing_count == live + retired, sales and
    # gross derived from rows, integer split closing exactly), the
    # retired-listing-stays rule with unrewritten history, the
    # cross-listing rating aggregate pinned at 3.75 and 30/7 with
    # per-listing agreement against api_ratings, seller isolation
    # plus the honest empty profile, the fail-closed account gate
    # family, the pure-read law with cross-face agreement against
    # dev_sales_board and api_view, and cross-restart byte identity
    # (AC-AMDP1..AC-AMDP8 pre-registered in the R2085
    # explore-queue claim row).
    ("ledger-apimarket-devprofile", os.path.join(
        "ledger", "test_apimarket_devprofile.py"), 8),
    # R2083 listing metadata revision seat: the append-only
    # apimarket_listing_revisions row with the listing row's base
    # metadata never rewritten, partial-edit semantics, the pinned
    # gate order (account, listing, ownership, retired, field
    # shape, content pre-gate, no-change), ownership/existence
    # refusals, retired-listing refusal with readable history, the
    # no-change refusal with the legal revise-back, effective
    # metadata on api_view/api_board/api_search plus the new
    # api_metadata_history read face, zero token movement and
    # cross-restart byte identity (AC-AMME1..AC-AMME8
    # pre-registered in the R2083 explore-queue claim row).
    ("ledger-apimarket-metadata", os.path.join(
        "ledger", "test_apimarket_metadata.py"), 8),
    # R2086 buyer-side watchlist seat: the pre-purchase intent face
    # (watch_api / unwatch_api / api_watchlist) with two append-only
    # tables, the pinned gate order (account, listing, retired,
    # duplicate), retired-new refusal while watched-before-retire
    # stays visible, unwatch-then-rewatch keeping both historical
    # rows while the live set holds exactly one, the first unwatch
    # stamp never rewritten, buyer isolation and honest empty
    # envelopes, zero token movement with frozen digests, and
    # cross-restart byte identity (AC-AMWL1..AC-AMWL8
    # pre-registered in the R2086 explore-queue claim row).
    ("ledger-apimarket-watchlist", os.path.join(
        "ledger", "test_apimarket_watchlist.py"), 8),
    # R2087 supply axis: the scarcity face nobody had (publish
    # gains an optional supply, purchase gains the exhaustion gate
    # after the buyer-specific gates and before any ledger
    # movement, api_supply reads supply/sold/remaining/sold_out
    # derived from the immutable purchase rows), plus the
    # idempotent pre-supply-database migration (AC-AMSP1..AMSP8
    # pre-registered in the R2087 explore-queue claim row).
    ("ledger-apimarket-supply", os.path.join(
        "ledger", "test_apimarket_supply.py"), 8),
    # R2088 refund / return axis: the buyer-side remedy door that
    # the irreversible purchase face never had (append-only refund
    # rows keyed on the purchase id, the four-entry ledger reversal
    # restoring buyer/seller/both pools exactly, the pinned gate
    # order, the no-overdraft funding gate, the refunded unit
    # returning to the shelf, additive refund columns on
    # api_view/api_library/api_sales and the api_refund provenance
    # face) - AC-AMRF1..AMRF8 pre-registered in the R2088
    # explore-queue claim row.
    ("ledger-apimarket-refund", os.path.join(
        "ledger", "test_apimarket_refund.py"), 8),
    # apimarket listing re-listing (relist) door - the missing
    # return leg of the delist face, plus the api_listing_lifecycle
    # read face - AC-AMRL1..AMRL8 pre-registered in the R2089
    # explore-queue claim row.
    ("ledger-apimarket-relist", os.path.join(
        "ledger", "test_apimarket_relist.py"), 8),
    ("ledger-apimarket-marketstats", os.path.join(
        "ledger", "test_apimarket_marketstats.py"), 8),
    # apimarket per-category demand - the demand counterpart of the
    # api_categories supply directory, with the same partition and
    # trade conservation laws as api_market_stats - criteria
    # AC-AMCD1..AC-AMCD8 pre-registered in the R2141 explore-queue
    # claim row BEFORE this suite existed.
    ("ledger-apimarket-categorydemand", os.path.join(
        "ledger", "test_apimarket_categorydemand.py"), 8),
    # apimarket buyer-side spend broken down by category - the
    # resident mirror of api_category_demand, purchase-side row
    # authority, effective-category seam and cash totals identical to
    # api_buyer_months - criteria AC-BCS1..AC-BCS8 pre-registered in
    # the R2149 explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-buyercategoryspend", os.path.join(
        "ledger", "test_apimarket_buyercategoryspend.py"), 8),
    # apimarket buyer-side spend broken down by seller - the seller
    # composition axis of the resident spend picture, purchase-side row
    # authority with a total order whose rank is a position, and cash
    # totals identical to api_buyer_category_spend - criteria
    # AC-BSS1..AC-BSS8 pre-registered in the R2158 explore-queue claim
    # row BEFORE this suite existed.
    ("ledger-apimarket-buyersellerspend", os.path.join(
        "ledger", "test_apimarket_buyersellerspend.py"), 8),
    # apimarket repeat-purchase structure - the retention axis the row
    # faces, the buyer profile, the seller profile and the category
    # demand face all stopped short of; net-purchase counting authority
    # so a refunded purchase never fakes a one-time buyer, seller and
    # market scopes with the honest difference between them, and
    # purchase-side category rows on the effective-bucket seam -
    # criteria AC-RPT1..AC-RPT8 pre-registered in the R2161
    # explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-repeatpurchase", os.path.join(
        "ledger", "test_apimarket_repeatpurchase.py"), 8),
    # apimarket watch-to-purchase conversion funnel - the conversion
    # rate, the conversion latency and the DIRECTIONAL law (a purchase
    # stamped before the watch can never convert) that the listing
    # demand counters never answered, watch-side category rows with the
    # pooled (non-additive) rate and average - criteria AC-WCV1..AC-WCV8
    # pre-registered in the R2162 explore-queue claim row BEFORE this
    # suite existed.
    ("ledger-apimarket-watchconversion", os.path.join(
        "ledger", "test_apimarket_watchconversion.py"), 8),
    # apimarket category refund months - the per-category per-month
    # buyer star-giving tendency - the five-bucket distribution, the
    # harsh/neutral/generous split, the effective-stars seam with its
    # revision counters and the market-relative tendency_delta that the
    # buyer profile count and average never answered - criteria
    # AC-BRP1..AC-BRP8 pre-registered in the R2164 explore-queue claim
    # row BEFORE this suite existed.
    ("ledger-apimarket-buyerratingpattern", os.path.join(
        "ledger", "test_apimarket_buyerratingpattern.py"), 8),
    # apimarket market activity heatmap - the always-complete 24-hour /
    # 7-weekday / 168-cell grid over the cash-basis trade pair, with
    # participant authority per bucket, the peak law (count, then gross,
    # then the lower index) and refund-only buckets that never become a
    # peak - criteria AC-MHH1..AC-MHH8 pre-registered in the R2165
    # explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-hourheatmap", os.path.join(
        "ledger", "test_apimarket_hourheatmap.py"), 8),
    # the buyer refund-propensity face - the refund count and amount
    # normalised by the resident own purchase base (every purchase
    # counts, refunds are one per purchase), the market count-rate
    # benchmark with its honest None edges, and the low-sample
    # shrinkage whose deviation is scaled by exactly n/(n+K) so a
    # one-purchase history cannot read as more dangerous than a long
    # one - criteria AC-RFP1..AC-RFP8 pre-registered in the R2166
    # explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-refundpropensity", os.path.join(
        "ledger", "test_apimarket_buyerrefundpropensity.py"), 8),
    # apimarket shelf-to-sale velocity - the time from the cycle
    # opening (the latest re-listing at or before the sale, else the
    # published stamp) to the first NET sale, with an honestly unsold
    # shelf that never drags the mean to zero, the pooled average and
    # median, the fastest / slowest extremes and the MARKET-scoped
    # category benchmark that stays comparable under a seller scope -
    # criteria AC-LV1..AC-LV8 pre-registered in the R2169 explore-queue
    # claim row BEFORE this suite existed.
    ("ledger-apimarket-listingvelocity", os.path.join(
        "ledger", "test_apimarket_listingvelocity.py"), 8),
    # apimarket monthly seller cohort - one listing event per
    # listing row and one re-listing event per re-listing row, the
    # cohort law (new exactly once, earliest month across the whole
    # history), the repeat-seller law and the honest empty -
    # criteria AC-MSC1..AC-MSC8 pre-registered in the R2181
    # explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-sellercohort", os.path.join(
        "ledger", "test_apimarket_sellercohort.py"), 8),
    # apimarket retirement to re-listing gap - each closed retirement
    # cycle paired with the return that opens the next one, a running
    # gap reported without a duration, and the pooled durations - 
    # criteria AC-ARG1..AC-ARG8 pre-registered in the R2180
    # explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-relistgap", os.path.join(
        "ledger", "test_apimarket_relistgap.py"), 8),
    # apimarket seller-side buyer concentration - the purchase-side
    # roll with the refund law (a fully refunded buyer stays at zero
    # weight), the share / herfindahl / pareto laws on integers, the
    # market-wide benchmark carried under a seller scope and strict
    # seller isolation - criteria AC-SBC1..AC-SBC8 pre-registered in
    # the R2170 explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-concentration", os.path.join(
        "ledger", "test_apimarket_concentration.py"), 8),
    # buyer-side spend concentration (two independent axes - one bucket
    # per seller and one per effective category - with the shared
    # total-order / share / herfindahl / pareto law, purchase-side row
    # authority, net spend authority keeping a fully refunded seller at
    # zero weight, cross-face identity with api_buyer_seller_spend and
    # strict buyer isolation) - criteria AC-BC1..AC-BC8 pre-registered
    # in the R2178 explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-buyerconcentration", os.path.join(
        "ledger", "test_apimarket_buyerconcentration.py"), 8),
    ("ledger-apimarket-sellercategorymix", os.path.join(
        "ledger", "test_apimarket_sellercategorymix.py"), 8),
    # seller repricing discipline (step percentages derived only from
    # two stored prices, repricing-side row authority, pooled mean /
    # median / absolute peak / signed sum, market benchmark under a
    # seller scope) - criteria AC-PVC1..AC-PVC8 pre-registered in the
    # R2171 explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-pricevolatility", os.path.join(
        "ledger", "test_apimarket_pricevolatility.py"), 8),
    # repricing STEP-SIZE BAND distribution (five pinned bands with
    # half-open intervals and the upper bound included, five bands
    # always present, count conservation per band and across faces,
    # share law, pooled absolute aggregates, smallest-magnitude tie
    # break for the modal band, market benchmark under a seller scope)
    # - criteria AC-PSD1..AC-PSD8 pre-registered in the R2198
    # explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-pricesteps", os.path.join(
        "ledger", "test_apimarket_pricesteps.py"), 8),
    ("ledger-apimarket-buyercohort", os.path.join(
        "ledger", "test_apimarket_buyercohort.py"), 8),
    # monthly buyer retention matrix (net-purchase cohort origin, a
    # contiguous cell grid from the cohort month to the last active
    # month, exact and cumulative retention, refund recomputation) -
    # criteria AC-BRT1..AC-BRT8 pre-registered in the R2175
    # explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-buyerretention", os.path.join(
        "ledger", "test_apimarket_buyerretention.py"), 8),
    # per-category monthly asking-price trend (point-in-time rebuild at
    # every UTC month end from the append-only price, category, delist
    # and relist history, contiguous window with honest zero months,
    # median change series) - criteria AC-CPM1..AC-CPM8 pre-registered
    # in the R2176 explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-categorypricemonths", os.path.join(
        "ledger", "test_apimarket_categorypricemonths.py"), 8),
    # per-category monthly SUPPLY trend (point-in-time rebuild at every
    # UTC month end from publish stamps, restocks, purchases, refunds,
    # delistings, re-listings and category revisions: in-stock /
    # sold-out / unlimited split, units still buyable, contiguous
    # window with honest zero months) - criteria AC-CSM1..AC-CSM8
    # pre-registered in the R2182 explore-queue claim row BEFORE this
    # suite existed.
    # apimarket per-category monthly sell-through velocity - each NET
    # sale bucketed by its own purchased_utc month, a contiguous window
    # over SALE months (zero months are honest rows), the cycle-opening
    # duration law and the sale-instant category seam - criteria
    # AC-CVMT1..AC-CVMT8 pre-registered in the R2186 explore-queue row
    # BEFORE this suite existed.
    ("ledger-apimarket-categoryvelocitymonths", os.path.join(
        "ledger", "test_apimarket_categoryvelocitymonths.py"), 8),
    # seller-side supply rollup - every listing the seller owns
    # rolled into live/retired partitions, tracked vs unlimited
    # shelves, sold-out and low-stock counts and four derived
    # totals, all riding the single _supply_full seam - criteria
    # AC-SSUP1..AC-SSUP8 pre-registered in the R2178 10/10
    # explore-queue row BEFORE this suite existed.
    ("ledger-apimarket-sellersupply", os.path.join(
        "ledger", "test_apimarket_sellersupply.py"), 8),
    ("ledger-apimarket-categorysupplymonths", os.path.join(
        "ledger", "test_apimarket_categorysupplymonths.py"), 8),
    # calendar-day trade timeline (cash-basis day bucketing, a
    # contiguous grid with honest zero days, inclusive start_day /
    # end_day clipping, an honest empty window, extremes over active
    # days only) that the month face, the hour-of-day heatmap and the
    # event feed never answered - criteria AC-MDL1..AC-MDL8
    # pre-registered in the R2178 explore-queue claim row BEFORE this
    # suite existed.
    ("ledger-apimarket-marketdaily", os.path.join(
        "ledger", "test_apimarket_marketdaily.py"), 8),
    # refund latency distribution (stamp-only durations from the sale
    # to the money coming back, a left-closed right-open six-band
    # partition, five aggregates over refunded rows only, same-date and
    # one-week crossings, a contiguous monthly leg with honest zero
    # months) that the refund propensity, register, exposure and
    # category-month faces never answered - criteria AC-RFLT1..AC-RFLT8
    # pre-registered in the R2179 explore-queue claim row BEFORE this
    # suite existed.
    ("ledger-apimarket-refundlatency", os.path.join(
        "ledger", "test_apimarket_refundlatency.py"), 8),
    # refund reason distribution (a strip+lower bucket key that folds
    # case and whitespace yet never merges different spellings, an
    # honest unlabeled bucket ordered last and excluded from the leading
    # cause, row/envelope/split conservation, a total order and
    # one-step freshness) that the refund register, refund door and
    # market stats faces never answered - criteria AC-RFR1..AC-RFR8
    # pre-registered in the R2187 explore-queue claim row BEFORE this
    # suite existed.
    ("ledger-apimarket-refundreasons", os.path.join(
        "ledger", "test_apimarket_refundreasons.py"), 8),
    # seller-side refund reason structure (the same narrow bucket law
    # scoped by the stored dev_account, the seller's own purchase
    # denominator, market benchmarks on a seller scope and None on the
    # market scope) - criteria AC-SRR1..AC-SRR8 pre-registered in the
    # R2190 explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-sellerrefundreasons", os.path.join(
        "ledger", "test_apimarket_sellerrefundreasons.py"), 8),
    # buyer watch-intent category mix (the live-watch row authority, the
    # purchased/open/delisted split on the roll, the (-watch_count,
    # -open_count, category) order with the unclassified bucket pinned
    # last, the share/herfindahl/pareto-on-integers law, the per-row and
    # envelope seller axis with the dev_account tie-break, the single
    # category seam, strict buyer isolation and the market-wide
    # benchmark) - criteria AC-BWCM1..AC-BWCM8 pre-registered in the
    # R2189 seed 2/10 explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-buyerwatchcategorymix", os.path.join(
        "ledger", "test_apimarket_buyerwatchcategorymix.py"), 8),
    # market-wide watch-volume monthly timeline (the cash-basis double
    # stamp, the contiguous month grid with an honest zero month, the
    # running active_count landing on the live watch count, the
    # event-derived participant law, the busiest-month tie-break and
    # the pure-read law) - criteria AC-MWM1..AC-MWM8 registered in the
    # R2189 seed 3/10 explore-queue claim row in the R2192 window.
    ("ledger-apimarket-marketwatchmonths", os.path.join(
        "ledger", "test_apimarket_marketwatchmonths.py"), 8),
    # per-category monthly watch flow (the cash-basis double stamp on a
    # category axis, the contiguous grid with an honest zero month, the
    # category-at-the-event-instant law, conservation three ways,
    # participant distinctness, the include_uncategorized gate and the
    # pure-read/restart law) - criteria AC-CWM1..AC-CWM8 registered in
    # the R2210 explore-queue claim row BEFORE the code.
    ("ledger-apimarket-categorywatchmonths", os.path.join(
        "ledger", "test_apimarket_categorywatchmonths.py"), 8),
    # per-category monthly watch-to-purchase conversion (the watch-month
    # cohort law, the converted/pre_owned/pending legs with a refunded
    # purchase reading pending, the contiguous grid with a None rate on
    # a zero month, the watch-instant category seam, the true-market
    # benchmark column, conservation and identity against the two source
    # faces, the include_uncategorized gate and the pure-read law) -
    # criteria AC-CWC1..AC-CWC8 registered in the R2230 explore seed row
    # 5/6 BEFORE the code, in the R2237 window.
    ("ledger-apimarket-categorywatchconversionmonths", os.path.join(
        "ledger", "test_apimarket_categorywatchconversionmonths.py"), 8),
    # seller-side monthly watch-inflow timeline (the shared cash-basis
    # double stamp on a seller scope, the contiguous grid with a flat
    # zero month, the running net landing on the live count, the
    # busiest-month tie-break, scope identity with the market face plus
    # strict isolation, the account gate and the pure-read/restart law)
    # - criteria AC-SWM1..AC-SWM8 registered in the R2202 seed explore
    # claim row BEFORE the code, in the R2204 window.
    ("ledger-apimarket-sellerwatchmonths", os.path.join(
        "ledger", "test_apimarket_sellerwatchmonths.py"), 8),
    # seller-scoped monthly watch-to-purchase conversion (the watch-month
    # cohort law with an unwatch proven not to be an event, the three
    # legs with pre_owned excluded from the funnel, the contiguous grid
    # with an honest zero month, strict isolation partitioning the
    # market, the monthly market benchmark column that the market scope
    # itself never carries, identity against api_market_conversion_months
    # and api_seller_watch_months, the usr: gate and the pure-read law)
    # - criteria AC-SWCV1..AC-SWCV8 registered in the R2240 explore seed
    # row a BEFORE the code, in the R2241 window.
    ("ledger-apimarket-sellerwatchconversionmonths", os.path.join(
        "ledger", "test_apimarket_sellerwatchconversionmonths.py"), 8),
    # buyer-side monthly watch flow (the cash-basis double stamp on the
    # buyer axis, the contiguous grid whose zero month sits next to a
    # month that only carried a purchase, the keyword-free directional
    # conversion law booked in the WATCH month, conservation and both
    # peak laws, cross-face identity with api_watchlist plus strict
    # isolation, the account gate and the pure-read/restart law)
    # - criteria AC-BWM1..AC-BWM8 registered in the R2213 explore claim
    # row BEFORE the code, in the R2213 window.
    ("ledger-apimarket-buyerwatchmonths", os.path.join(
        "ledger", "test_apimarket_buyerwatchmonths.py"), 8),
    # market-wide monthly supply timeline (the gross flow booked in
    # each event's own stamp month - cycles opened at publish and at
    # each re-list, closed at delist, units added by publish and
    # restock, units sold net of refunds - over a contiguous grid
    # with an honest zero month, the month-end sampling law on live
    # shelves and distinct sellers, conservation three ways including
    # the running opened-minus-closed identity, both peak laws with
    # the earlier-month tie-break, the honest empty market-scope
    # envelope and the pure-read/restart law)
    # - criteria AC-MSM1..AC-MSM8 registered in the R2214 explore
    # claim row BEFORE the code, in the R2214 window.
    ("ledger-apimarket-marketsupplymonths", os.path.join(
        "ledger", "test_apimarket_marketsupplymonths.py"), 8),
    # per-category monthly pre-sale question volume (the booking law
    # that books a question in its own asked_utc month and in the
    # category in force at that instant, the answering law that
    # credits the answered leg to the ASKING month and bucket, the
    # contiguous grid with an honest zero month, per-cell running
    # accumulators, the uncategorized bucket last and the
    # include_uncategorized scope that recomputes every aggregate,
    # the fail-closed bool gate, cross-face identity with the market
    # and seller question faces, the earlier-month peak tie-break and
    # the pure-read/restart law)
    # - criteria AC-CQM1..AC-CQM8 registered in the R2213 explore
    # seed row in the R2215 window, anchors checked before the code.
    ("ledger-apimarket-categoryquestionmonths", os.path.join(
        "ledger", "test_apimarket_categoryquestionmonths.py"), 8),
    # per-category monthly after-sales claim pressure (the booking law
    # that books a claim in the month of its own opened_utc AND in the
    # category in force at that instant, the api_claims status seam
    # partitioning claim_count, money on the claim side so a refund with
    # no claim never appears, the contiguous grid with an honest zero
    # month, per-cell running accumulators, the uncategorized bucket
    # last and the include_uncategorized scope that recomputes every
    # aggregate, the fail-closed bool gate, cross-face identity with
    # api_market_claim_months, the earlier-month peak tie-break and the
    # pure-read/restart law)
    # - criteria AC-CKM1..AC-CKM8 registered in the R2213 explore
    # seed row in the R2229 window, anchors checked before the code.
    ("ledger-apimarket-categoryclaimmonths", os.path.join(
        "ledger", "test_apimarket_categoryclaimmonths.py"), 8),
    # market-wide monthly retirement / re-listing timeline (the
    # cash-basis double stamp that never rewrites the delisting month,
    # the contiguous grid with an honest zero month, the same-month
    # flow ratio that stays None on a pure-return month, retention and
    # the two running accumulators, event-derived participants, the
    # earlier-month peak tie-break, cross-face identity with
    # api_relist_gap, and the pure-read law) - criteria
    # AC-MRM1..AC-MRM8 registered in the R2189 seed 9/10 explore-queue
    # claim row BEFORE the code, in the R2200 window.
    ("ledger-apimarket-ratingmonths", os.path.join(
        "ledger", "test_apimarket_ratingmonths.py"), 8),
    # seller monthly rating intake with the five-bucket histogram and
    # the reply coverage column (the booking law on rated_utc where a
    # revision moves the effective stars without moving the month, the
    # contiguous grid with an honest zero month, the star law with the
    # pooled envelope average that is never a mean of monthly means, the
    # reply seam reused, the market benchmark on a seller scope only,
    # cross-face identity with api_market_rating_months, the fail-closed
    # account gate and the pure-read law) - criteria AC-SRT1..AC-SRT8
    # registered in the R2230 4/6 explore-queue claim row BEFORE the
    # code, in the R2236 window.
    ("ledger-apimarket-sellerratingmonths", os.path.join(
        "ledger", "test_apimarket_sellerratingmonths.py"), 8),
    # per-category monthly rating intake on the month axis (the
    # booking law on rated_utc with the revision seam moving only the
    # effective stars, the category seam so a later revise_category
    # never rewrites a booked month, the contiguous grid with an honest
    # zero month, the cells summing into their row, the pooled envelope
    # average, the uncategorized flag, and the pure-read law) -
    # criteria AC-CRA1..AC-CRA8 registered in the R2240 explore-queue
    # 2/6 seed row BEFORE the code, in the R2242 window.
    ("ledger-apimarket-categoryratingmonths", os.path.join(
        "ledger", "test_apimarket_categoryratingmonths.py"), 8),
    # market-wide pre-sale question volume on the month axis (the
    # booking law that credits the answering leg to the asking month, an
    # answer landing after the last asking month never extending the
    # grid, the contiguous grid with an honest zero month, the answer
    # rate arithmetic, the participant asymmetry, the earlier-month peak
    # tie-break, cross-face identity against the seller and buyer
    # question faces, and the pure-read law) - criteria
    # AC-MQM1..AC-MQM8 registered in the R2202 explore-queue seed row
    # BEFORE the code, in the R2205 window.
    ("ledger-apimarket-questionmonths", os.path.join(
        "ledger", "test_apimarket_questionmonths.py"), 8),
    # monthly activity-volume timeline over the merged feed (every event
    # books in the month of its own immutable stamp and a revision is its
    # own event, the contiguous grid with an honest zero month, the
    # three-way conservation of family counts, the earlier-month peak
    # tie-break and the pinned feed rank on a family tie, the window /
    # kinds / seller filters composing as in api_market_feed, the
    # fail-closed gate chain, cross-face identity against the feed
    # total, and the pure-read law) - criteria AC-FMD1..AC-FMD8
    # registered in the R2212 explore-queue claim row BEFORE the code.
    ("ledger-apimarket-feedmonths", os.path.join(
        "ledger", "test_apimarket_feedmonths.py"), 8),
    # seller answer cadence on the month axis (an answer books in the
    # month of its own answered_utc, never the asked month, so a silent
    # seller reads as an honest zero row; latency still measured across
    # the boundary, the backlog split, the contiguous grid with None
    # latencies on a zero month, the running accumulator, the peak
    # tie-break, strict seller isolation and the pure-read law) -
    # criteria AC-SAM1..AC-SAM8 registered in the R2202 explore-queue
    # seed 2/8 row BEFORE the code, in the R2206 window.
    ("ledger-apimarket-sellermonths", os.path.join(
        "ledger", "test_apimarket_sellermonths.py"), 8),
    # seller-side INCOMING question pressure on the month axis (a
    # question books in the month of its own asked_utc and the
    # answering leg is credited to the ASKING month, so a March
    # discharge of a January question raises only January; the
    # contiguous grid with an honest zero row whose answer_rate is
    # None, both monotone running accumulators landing on the envelope
    # totals, event-derived participants, the earlier-month peak
    # tie-break, strict seller isolation, the owned-listing envelope
    # and the pure-read law) - criteria AC-SQM1..AC-SQM8 registered in
    # the R2230 explore-queue seed 1/6 row BEFORE the code, in the
    # R2231 window.
    ("ledger-apimarket-sellerquestionmonths", os.path.join(
        "ledger", "test_apimarket_sellerquestionmonths.py"), 8),
    # buyer-side ANSWER WAIT on the month axis (an answer books in the
    # month of its own answered_utc, so a February question discharged
    # in March leaves February an honest zero row; the wait is measured
    # asked->answered with the integer floor mean, honest None
    # latencies on a zero month, the backlog split, the monotone
    # running accumulator landing on the envelope total, the
    # earlier-month peak tie-break, strict buyer isolation, the
    # asked-side envelope against the answered-side rows, the
    # api_buyer_questions identity and the pure-read law) - criteria
    # AC-BAW1..AC-BAW8 registered in the R2230 explore-queue seed 2/6
    # row BEFORE the code, in the R2232 window.
    ("ledger-apimarket-buyeranswerwait", os.path.join(
        "ledger", "test_apimarket_buyeranswerwait.py"), 8),
    # apimarket market-wide monthly question backlog - the debt
    # axis (open at month end) the arrival and inbox faces lack
    ("ledger-apimarket-backlogmonths", os.path.join(
        "ledger", "test_apimarket_backlogmonths.py"), 8),
    ("ledger-apimarket-marketrelistmonths", os.path.join(
        "ledger", "test_apimarket_marketrelistmonths.py"), 8),
    # seller repricing cadence on the month axis (the step attribution
    # law that never rewrites an earlier month, the contiguous grid with
    # an honest zero month, conservation including the up/down split, the
    # monotone running accumulator, the pooled magnitude law that the
    # mean-of-monthly-means answers differently, the scope law with the
    # peak tie-break, and the pure-read law) - criteria AC-SPC1..AC-SPC8
    # registered in the R2189 seed 10/10 explore-queue claim row BEFORE
    # the code, in the R2201 window.
    ("ledger-apimarket-sellerpricecadencemonths", os.path.join(
        "ledger", "test_apimarket_sellerpricecadencemonths.py"), 8),
    # seller price response to demand (the UNION month grid joining the
    # revision, watch, unwatch and question legs on one UTC month axis; a
    # response month needs a revision AND demand, a demand month needs a
    # positive watch delta or a question, the rate is None with no demand,
    # strict seller isolation, the market benchmark that never measures
    # itself, and cross-face identity against all three source faces) -
    # criteria AC-SPD1..AC-SPD8 registered in the R2230 seed 6/6
    # explore-queue claim row BEFORE the code, in the R2240 window.
    ("ledger-apimarket-sellerpricedemandmonths", os.path.join(
        "ledger", "test_apimarket_sellerpricedemandmonths.py"), 8),
    # buyer-side monthly refund flow (a refund books in the UTC month of its
    # own refunded_utc, never the purchase month, with honest zero months and
    # the pooled money average)
    ("ledger-apimarket-buyerrefundmonths", os.path.join(
        "ledger", "test_apimarket_buyerrefundmonths.py"), 8),
    # seller-side monthly refund flow (two clocks: a purchase books gross in
    # its own purchased_utc month and a refund books in its own refunded_utc
    # month, so a month can honestly refund more than it sold; the rate is
    # None on a zero-gross month and is never clamped) - criteria
    # AC-SRFM1..AC-SRFM8 registered in the R3152 explore-queue claim row
    # BEFORE the code.
    ("ledger-apimarket-sellerrefundmonths", os.path.join(
        "ledger", "test_apimarket_sellerrefundmonths.py"), 8),
    # seller-side monthly claim pressure (a claim books in the UTC month of
    # its own opened_utc, a later refund/answer/withdrawal never re-dates it
    # nor invents a row, money stays on the claim side with the count-ratio
    # refund rate None on a zero-claim month, honest zero months carried
    # flat, the five-state partition and strict seller isolation) -
    # criteria AC-SCLM1..AC-SCLM8 registered in the R3153 explore-queue
    # claim row BEFORE the code.
    ("ledger-apimarket-sellerclaimmonths", os.path.join(
        "ledger", "test_apimarket_sellerclaimmonths.py"), 8),
    # buyer-side monthly claim OUTCOME mix (a claim books in the month of
    # its own resolution stamp - a cross-month refund books in the refund
    # month and never in the opened month, an open claim enters no month
    # row, the shares divide by resolved_count and read None on a month
    # that closed nothing, latency is pooled over the closed claims from
    # two stored stamps only, honest zero months carried flat, earlier
    # peak tie-break and strict buyer isolation with lifetime identity
    # against api_buyer_claim_months) - criteria AC-BCO1..AC-BCO8
    # registered in the R3155 explore-queue claim row BEFORE the code.
    ("ledger-apimarket-buyerclaimoutcomemonths", os.path.join(
        "ledger", "test_apimarket_buyerclaimoutcomemonths.py"), 8),
    # market-wide monthly achieved ticket size (a sale books only in the
    # UTC month of its own purchased_utc, a later refund rewrites no
    # month and removes no row while refunded_sale_count keeps it
    # visible, mean/median/p90/min/max over the month's tickets, a
    # contiguous grid with an honest zero month carrying the running
    # cash, the earlier-month peak tie-break, and per-month gross +
    # lifetime mean identity against api_market_months and
    # api_market_ticket_size) - criteria AC-MTM1..AC-MTM8 registered in
    # the R3387 explore-queue claim row BEFORE the code.
    ("ledger-apimarket-marketticketsizemonths", os.path.join(
        "ledger", "test_apimarket_marketticketsizemonths.py"), 8),
    # market-wide monthly restock pressure (a restock books in its own
    # restocked_utc month, the sold-out denominator is sampled by the
    # same law as the market supply face, coverage is measured against
    # the PREVIOUS month-end sold-out count, sold-out episodes carry a
    # pooled recovery latency with refund recoveries named apart, the
    # grid is contiguous with honest zero months and the totals agree
    # with the seller restock face) - criteria AC-MRS1..AC-MRS8
    # registered in the R2240 explore-queue seed row BEFORE the code.
    ("ledger-apimarket-marketrestockmonths", os.path.join(
        "ledger", "test_apimarket_marketrestockmonths.py"), 8),
    # per-category monthly RESTOCK pressure (a restock books in the UTC
    # month of its own restocked_utc AND under the category in force at
    # that stamp, the sold-out denominator is sampled by the same trio
    # the category supply face uses, coverage divides by the PREVIOUS
    # month-end same-bucket count, an episode books under its START
    # bucket while its restock books under the stamp bucket, and every
    # month row equals its cells and the market face totals) -
    # criteria AC-CRS1..AC-CRS8 registered in the R2248 explore-queue
    # seed row and the R3156 PIN BEFORE the code.
    ("ledger-apimarket-categoryrestockmonths", os.path.join(
        "ledger", "test_apimarket_categoryrestockmonths.py"), 8),
    # buyer-side monthly pre-sale question volume (a question books in the
    # UTC month of its own immutable asked_utc, the answering leg is
    # credited to the ASKING month and a later answer moves nothing, the
    # grid runs over asking months only so the answer month adds no row,
    # an honest zero month carries a None answer_rate, per-month and
    # lifetime participant counts are event-derived, the peak breaks a tie
    # toward the earlier month, strict buyer isolation holds, and the
    # lifetime totals reconcile against api_buyer_questions and
    # api_market_question_months) - criteria AC-BQM1..AC-BQM8 registered in
    # the R2248 explore-queue seed row and the R3157 PIN BEFORE the code.
    ("ledger-apimarket-buyerquestionmonths", os.path.join(
        "ledger", "test_apimarket_buyerquestionmonths.py"), 8),
    # seller-scoped monthly retirement flow (a retirement books in the
    # UTC month of its own delisted_utc and the RETURN LEG is judged at
    # that same month, so a later re-listing never rewrites the month the
    # shelf left in - the deliberate opposite of the market face's cash
    # basis; the cycle pairing is re-list cycle == retire cycle + 1, the
    # withdrawn units come from the shared point-in-time supply law with
    # unlimited shelves counted as unknown rather than zero) - criteria
    # AC-SDL1..AC-SDL8 registered in the R2248 c explore-queue seed row
    # and pinned in the R3158 row BEFORE the code.
    ("ledger-apimarket-sellerdelistmonths", os.path.join(
        "ledger", "test_apimarket_sellerdelistmonths.py"), 8),
    # market seller register churn (month-end register sampled through the
    # shared point-in-time law, a sold-out shelf still keeps its seller,
    # joined split into new versus returning, whole-seller exits separated
    # from partial retreats, departing tenure and the earlier-month peak
    # tie) - criteria AC-SSC1..AC-SSC8 registered in the R2248 d
    # explore-queue seed row and pinned in the R3159 row BEFORE the code.
    ("ledger-apimarket-sellerchurnmonths", os.path.join(
        "ledger", "test_apimarket_sellerchurnmonths.py"), 8),
    # market monthly discount-EVENT flow (a discount is one revision
    # strictly below the price live before it, booked in its own month; a
    # later revision reaching the pre-discount price makes it undone, else
    # it stands; category at the event instant, pooled averages, and the
    # cadence face as the cross-face anchor) - criteria AC-MDK1..AC-MDK8
    # registered in the R2248 e explore-queue seed row and pinned in the
    # R3160 row BEFORE the code.
    ("ledger-apimarket-discountmonths", os.path.join(
        "ledger", "test_apimarket_discountmonths.py"), 8),
    # buyer-side monthly claim flow (a claim books in the UTC month of its
    # own opened_utc, a later refund never re-dates it nor invents a row
    # in the refund month, honest zero months carried flat, the five-state
    # partition, the closed share and the buyer follow-up note count) -
    # criteria AC-BCM1..AC-BCM8 registered in the R2209 explore-queue
    # claim row BEFORE the code.
    ("ledger-apimarket-buyerclaimmonths", os.path.join(
        "ledger", "test_apimarket_buyerclaimmonths.py"), 8),
    # rating reply latency (the waiting time between a buyer rating and
    # the seller's first reply, the outstanding half kept as None rather
    # than a fabricated zero, the total order, and the revision seams
    # leaving the historical clock untouched) - criteria AC-RRL1..AC-RRL8
    # registered in the R2189 seed 5/10 explore-queue claim row in the
    # R2193 window.
    ("ledger-apimarket-ratingreplylatency", os.path.join(
        "ledger", "test_apimarket_ratingreplylatency.py"), 8),
    # seller monthly rating-reply cadence (a reply books in the month of
    # its own replied_utc never the rating month, latency still measured
    # across the boundary, the backlog split, the contiguous grid with
    # None latencies on a zero month, the running accumulator, the peak
    # tie-break, the scope law with cross-face identity against
    # api_rating_reply_latency, and the pure-read law) - criteria
    # AC-SRM1..AC-SRM8 registered in the R2213 explore-queue seed row in
    # the R2217 window (disclosed - the R2137/R2141/R2144 precedent).
    ("ledger-apimarket-sellerreplymonths", os.path.join(
        "ledger", "test_apimarket_sellerreplymonths.py"), 8),
    # apimarket seller monthly replenishment cadence - the booking law
    # (a revision books in its own restocked_utc month, an unlimited
    # shelf never carries one), the cadence law over a scope's own
    # consecutive revisions with honest None gaps, the direction law
    # (thickening/thinning/flat over the last two active months), the
    # conservation and integer-floor average, the peak law with the
    # earlier-month tie-break, the scope law with the cross-face
    # identity against api_seller_supply, and the pure-read law -
    # criteria AC-RSM1..AC-RSM9 registered in the R2213 explore-queue
    # seed row claimed in R2222 BEFORE this suite existed.
    ("ledger-apimarket-sellerrestockmonths", os.path.join(
        "ledger", "test_apimarket_sellerrestockmonths.py"), 9),
    # apimarket market-wide monthly watch-to-purchase conversion - the
    # booking law (a watch books in its own watched_utc month and an
    # unwatch never moves it, the disclosed asymmetry against the live
    # set funnel face), the directional law shared with
    # api_watch_conversion, the contiguous grid with an honest zero
    # month, the pooled rate and latency law and the refund-to-pending
    # net law - criteria AC-MCV1..AC-MCV8 registered in the R2213
    # explore-queue seed row claimed in R2219 BEFORE this suite existed.
    ("ledger-apimarket-marketconversionmonths", os.path.join(
        "ledger", "test_apimarket_marketconversionmonths.py"), 8),
    # apimarket buyer price-reaction face - the watch-time price anchor
    # (a later revision never re-dates it), the observed price (frozen
    # purchase price_paid for a converted watch, on-record values
    # otherwise), the drop/flat/rise direction law with the pre_owned
    # exemption from the funnel, and the bucket conservation plus the
    # integer-floor average and both extremes - criteria AC-BPR1..
    # AC-BPR8 registered in the R2213 explore-seed row claimed in R2226
    # BEFORE this suite existed.
    ("ledger-apimarket-buyerpricereaction", os.path.join(
        "ledger", "test_apimarket_buyerpricereaction.py"), 8),
    # apimarket seller-side monthly returning-buyer face - the net
    # authority (a refund removes the buyer from the month, moves a
    # seller-first month forward and erases a fully refunded buyer), the
    # returning law that only a strictly earlier seller-first month
    # counts (the disclosed asymmetry against api_repeat_purchase's
    # two-or-more-purchases lifetime law), the contiguous year-crossing
    # grid with honest zero rows, the newcomer credit and money-split
    # conservation, strict seller isolation and the prefix gate -
    # criteria AC-SRB1..AC-SRB8 registered in the R2213 explore-seed row
    # claimed in R2228 BEFORE this suite existed.
    ("ledger-apimarket-sellerrepeatmonths", os.path.join(
        "ledger", "test_apimarket_sellerrepeatmonths.py"), 8),
    # refund load (cash-basis bucketing, a refund-only month carrying
    # zero trade, honest None rates wherever nothing settled, the two
    # dissociated extremes) that the category demand, market months and
    # refund register faces never answered - criteria AC-CRM1..AC-CRM8
    # pre-registered in the R2163 explore-queue claim row BEFORE this
    # suite existed.
    ("ledger-apimarket-categoryrefundmonths", os.path.join(
        "ledger", "test_apimarket_categoryrefundmonths.py"), 8),
    # apimarket asking-price distribution - the quartiles, median,
    # ninetieth percentile and spread that the catalog band, the
    # single listing position and the market average never answered;
    # live scope by default, one row per effective category bucket,
    # the linear-interpolation quantile law and an asking-price (not
    # turnover) face - criteria AC-MPP1..AC-MPP8 pre-registered in
    # the R2160 explore-queue claim row BEFORE this suite existed.
    ("ledger-apimarket-pricepercentiles", os.path.join(
        "ledger", "test_apimarket_pricepercentiles.py"), 8),
    # apimarket achieved ticket-size distribution - what a sale actually
    # costs, net-refund authority by default, cross-face identity with
    # the market stats on both axes - criteria AC-MTS1..AC-MTS8
    # pre-registered in the R2184 explore-queue claim row BEFORE this
    # suite existed.
    ("ledger-apimarket-ticketsize", os.path.join(
        "ledger", "test_apimarket_ticketsize.py"), 8),
    # apimarket claim response latency scorecard - every claim leg as a
    # duration measured from the claim's own opened stamp, never a wall
    # clock, with the seller aggregates - criteria AC-CLT1..AC-CLT8
    # pre-registered in the R2159 explore-queue claim row BEFORE this
    # suite existed.
    ("ledger-apimarket-claimlatency", os.path.join(
        "ledger", "test_apimarket_claimlatency.py"), 8),
    # apimarket buyer purchase-gap rhythm - activity on NET purchase
    # months, gap_months == span_months - 1, aggregates plus a trailing
    # silence measured against an explicit as_of and never a wall clock
    # - criteria AC-BGM1..AC-BGM8 pre-registered in the R2189
    # explore-queue seed 7/10 row BEFORE this suite existed.
    ("ledger-apimarket-buyergapmonths", os.path.join(
        "ledger", "test_apimarket_buyergapmonths.py"), 8),
    # apimarket market-wide claim monthly timeline - claims bucketed on
    # their own opened month with the api_claims status seam and the
    # frozen disputed money - criteria AC-MCM1..AC-MCM8 pre-registered
    # in the R2189 explore-queue seed 6/10 row BEFORE this suite
    # existed.
    ("ledger-apimarket-claimmonths", os.path.join(
        "ledger", "test_apimarket_claimmonths.py"), 8),
    # apimarket market-wide monthly provider-identity redeclaration
    # timeline - base registrations and revision rows bucketed on
    # their OWN utc stamp, contiguous grid with honest zero months,
    # distinct-account law and the monotone lifetime accumulator -
    # criteria AC-PIM1..AC-PIM8 pre-registered in the R2202
    # explore-queue seed row BEFORE this suite existed.
    ("ledger-apimarket-marketprovidermonths", os.path.join(
        "ledger", "test_apimarket_marketprovidermonths.py"), 8),
    # apimarket buyer account profile - the aggregate counterpart of
    # dev_profile (sellers) and api_market_stats (whole market), with
    # aggregates only so the row face stays api_library - criteria
    # AC-AMBY1..AC-AMBY8 pre-registered in the R2091 explore-queue
    # claim row BEFORE this suite existed.
    ("ledger-apimarket-buyerprofile", os.path.join(
        "ledger", "test_apimarket_buyerprofile.py"), 8),
    # apimarket seller rating-reply door - the missing response leg
    # of the two-arrow trust surface (one immutable reply per rating,
    # ownership gate, retired listing stays answerable) - criteria
    # AC-AMRP1..AC-AMRP8 pre-registered in the R2093 explore-queue
    # claim row BEFORE this suite existed.
    ("ledger-apimarket-ratreply", os.path.join(
        "ledger", "test_apimarket_ratingreply.py"), 8),
    # AC-AMRV1..AC-AMRV8 pre-registered in the R2094 explore-queue
    # claim row BEFORE this suite existed: buyer rating revision
    # door + rating history face + one effective-value seam.
    ("ledger-apimarket-ratingrev", os.path.join(
        "ledger", "test_apimarket_ratingrev.py"), 8),
    # AC-AMRS1..AC-AMRS8 pre-registered in the R2095 explore-queue
    # claim row BEFORE this suite existed: seller supply-replenishment
    # door (append-only restock rows, effective supply = base + sum),
    # replenishment history face and one scarcity seam behind both the
    # purchase gate and api_supply.
    ("ledger-apimarket-restock", os.path.join(
        "ledger", "test_apimarket_restock.py"), 8),
    # AC-AMI1..AC-AMI8 pre-registered in the R2096 explore-queue
    # claim row BEFORE this suite existed: the seller-side
    # unanswered-rating inbox read face (all ratings of the seller
    # merged across listings, only the unanswered ones, oldest debt
    # first, conversation arithmetic, effective stars, retired
    # listings keep their debt, seller isolation, pure read).
    ("ledger-apimarket-sellerinbox", os.path.join(
        "ledger", "test_apimarket_sellerinbox.py"), 8),
    # AC-AMDM1..AC-AMDM8 pre-registered in the R2112 explore-queue
    # claim row BEFORE this suite existed: the seller-side demand read
    # face (every listing of the seller as a row, live watches only,
    # net conversion through unrefunded purchases, retired listings
    # keep demand, effective-metadata and current-price seams, seller
    # isolation, pure read) plus the report attention consumer.
    ("ledger-apimarket-listingdemand", os.path.join(
        "ledger", "test_apimarket_listingdemand.py"), 8),
    # AC-RPX1..AC-RPX8 registered in the R2115 explore-queue claim row
    # before this suite existed (honesty note: the product code landed
    # earlier in the same window, disclosed in that row): the seller
    # refund exposure face - unrefunded purchases' stored dev_share
    # against the live ledger balance, dense listing-owned row set,
    # liability never recomputed from a price, refunds moving both
    # sides by the same amount, the funding/covered law, retirement
    # keeping the obligation, the account gate before any read, pure
    # read, cross-restart identity and the report attention consumer
    # (refund_risk family, REPORT_SCHEMA 8).
    ("ledger-apimarket-refundexposure", os.path.join(
        "ledger", "test_apimarket_refundexposure.py"), 8),
    # AC-AMLG1..AC-AMLG8 pre-registered in the R2126 explore-queue
    # claim row BEFORE this suite existed: the seller settlement
    # statement face - the live ledger balance joined to that
    # account's own entries newest first, derived credit/debit
    # totals, oldest-tail truncation, the purchase-credit and
    # refund-debit semantics, zero movement from publish/repricing/
    # metadata/restock/lifecycle, the gate family and its order,
    # honest absence, pure read and cross-restart identity.
    ("ledger-apimarket-sellerledger", os.path.join(
        "ledger", "test_apimarket_sellerledger.py"), 8),
    # AC-AMLGB1..AC-AMLGB8 pre-registered in the R2128 explore-queue
    # claim row BEFORE this suite existed: the buyer settlement
    # statement (the mirror of the seller statement) - live balance
    # through the same seam plus the buyer's own entries newest first,
    # derived credit/debit totals, oldest-tail truncation, the
    # purchase-debit and refund-credit semantics, zero movement from
    # publish/repricing/metadata/restock/lifecycle/rating/reply/
    # watch/question doors, the gate family and its order, honest
    # absence, pure read and cross-restart identity.
    ("ledger-apimarket-buyerledger", os.path.join(
        "ledger", "test_apimarket_buyerledger.py"), 8),
    # AC-AMCL1..AC-AMCL8 pre-registered in the R2129 explore-queue
    # claim row BEFORE this suite existed: the post-sale claim
    # registry - one append-only claim per purchase (disputed price
    # stored with it), status derived from the refunds table only,
    # the pinned gate order, buyer/seller/market views through one
    # filter pair, oldest-first queue, pure read and cross-restart
    # identity.
    ("ledger-apimarket-claims", os.path.join(
        "ledger", "test_apimarket_claims.py"), 8),
    # AC-AMCR1..AC-AMCR8 pre-registered in the R2130 explore-queue
    # claim row BEFORE this suite existed: the seller answer door for a
    # claim - one append-only response per claim, the pinned gate order,
    # a one-seam status derivation with refunded beating answered, the
    # answer keys on all three queue views, pure read and restart
    # identity.
    ("ledger-apimarket-claims-respond", os.path.join(
        "ledger", "test_apimarket_claims_respond.py"), 8),
    # AC-AMCW1..AC-AMCW8 pre-registered in the R2131 explore-queue
    # claim row BEFORE this suite existed: the buyer withdrawal door
    # that closes a claim - one append-only withdrawal per claim, the
    # pinned gate order, a one-seam status derivation
    # (refunded > withdrawn > answered > open), the withdrawal key on
    # all three queue views, pure read, restart identity.
    ("ledger-apimarket-claims-withdraw", os.path.join(
        "ledger", "test_apimarket_claims_withdraw.py"), 8),
    # AC-AMCN1..AC-AMCN8 pre-registered in the R2137 explore-queue row
    # BEFORE this suite existed: the buyer follow-up note that makes the
    # claim thread two-way - one append-only note per claim, the pinned
    # gate order, the claim thread read face with its enumerated event
    # stream and same-second rank, the disputed flag, party gating,
    # pure read and restart identity.
    ("ledger-apimarket-claimnote", os.path.join(
        "ledger", "test_apimarket_claimnote.py"), 8),
    # AC-AMCT1..AC-AMCT8 pre-registered in the R2132 explore-queue row
    # BEFORE this suite existed: the category directory axis - the
    # publish-time category declaration and its pre-gate, the exact
    # api_search filter, and the api_categories directory with its
    # conservation law, partition/live-price law, pure read, the
    # idempotent pre-category migration and restart identity.
    ("ledger-apimarket-category", os.path.join(
        "ledger", "test_apimarket_category.py"), 8),
    # AC-AMRC1..AC-AMRC8 pre-registered in the R2133 explore-queue row
    # BEFORE this suite existed: the review cycle law - a refusal is no
    # longer terminal, the seller resubmission door, the queue and
    # public faces reading the current cycle verdict through one seam,
    # the seller-side review status face, the write-once-per-cycle
    # history, zero token movement, the idempotent pre-cycle migration
    # and restart identity.
    ("ledger-apimarket-reviewcycle", os.path.join(
        "ledger", "test_apimarket_reviewcycle.py"), 8),
    # AC-REVM1..AC-REVM8 pre-registered in the R2097 explore-queue
    # claim row BEFORE this suite existed: the seller-side monthly
    # revenue timeline read face (cash basis - a sale books in the
    # UTC month of its purchase, a refund books in the UTC month it
    # was refunded and never rewrites the sale month, so a later
    # month refund shows an honestly negative net there; lifetime
    # conservation against raw rows, seller isolation, honest empty
    # envelope, account gate before any read, pure read).
    ("ledger-apimarket-revenuemonths", os.path.join(
        "ledger", "test_apimarket_revenuemonths.py"), 8),
    # AC-AMMM1..AC-AMMM8 pre-registered in the R2099 explore-queue
    # claim row BEFORE this suite existed: the market-wide monthly
    # trade timeline (cash basis - a sale books in the UTC month of
    # its purchase, a refund books in the UTC month it was refunded
    # and never rewrites the sale month; participant counts from
    # purchases only so a refund-only month honestly reports zero;
    # lifetime conservation against api_market_stats, the raw rows and
    # the union of every seller's revenue months; no-arg pure read).
    ("ledger-apimarket-marketmonths", os.path.join(
        "ledger", "test_apimarket_marketmonths.py"), 8),
    # R2100 buyer-side monthly spend mirror: eleven-key envelope with
    # eleven-key month rows on the same cash-basis law (purchase books
    # in the purchased_utc month, refund in the refunded_utc month and
    # never rewriting the purchase month), buyer isolation, lifetime
    # conservation against api_buyer_profile and the raw rows, pure
    # read with zero token movement.
    ("ledger-apimarket-buyermonths", os.path.join(
        "ledger", "test_apimarket_buyermonths.py"), 8),
    # R2101 first CONSUMER of the market read faces: the settlement
    # report generator renders market totals, the market month table,
    # seller month tables with their sales rows and buyer profiles with
    # their month tables into one self-contained offline HTML page
    # (deterministic, fully escaped, standing AIGC/disclaimer markers,
    # pure read, no external reference).
    ("ledger-apimarket-report", os.path.join(
        "ledger", "test_apimarket_report.py"), 9),
    # R3194 gate on the R3193 product page: the five monthly market read
    # faces had an openable page since R3193 but only a generator-local
    # --verify flag, so the battery, matrix, census and closeout gate
    # could not see it. This row drives the generator own exported
    # functions (no renderer copy) and pins contract/CLI-render equality,
    # determinism, envelope conservation, honest empty cards, standing
    # AIGC plus non-advisory markers with an ASCII source, zero write
    # against the shipped snapshot and page files, hygiene, and the
    # registry count this suite records. (AC-MFRW1..AC-MFRW8 were
    # pre-registered in src/os/backlog.md at R3194 BEFORE this suite,
    # its label and this row existed.) R3195 added the copy-key contract
    # criteria AC-MFPC1..AC-MFPC6 (same board, PIN first): the key law
    # self-proves against the generator own reads, every required key is
    # refused by name when missing, the CLI refusal writes nothing, the
    # healthy bytes stay identical, the shape law and hygiene hold, and
    # the last arm weighs the declared count against what was recorded.
    # R3196 added the read-entry criteria AC-MFPR1..AC-MFPR5 and R3197 the
    # write-face criteria AC-MFPW1..AC-MFPW6 (both PIN-first on the same
    # board): three unreadable copy shapes are refused by name, and a
    # render-time failure no longer truncates the delivered files.
    # R3198 added AC-MFPX1..AC-MFPX2 (same board, PIN first): a render,
    # stage or swap failure now answers one E_MFP_WRITE line at rc=2 with
    # the stage named, and AC-MFPW5 was rewritten from the old rc=1 face.
    # R3199 added AC-MFPX3..AC-MFPX5 (same board, PIN first): a demo
    # world that cannot be built answers E_MFP_WORLD, an evidence log is
    # staged and a bad --log path still hands over the verify text, and a
    # failed --verify leaves the log it was asked for.
    # R3202 added AC-MFPX8: a proven log is named on stdout with the
    # read-back bytes, lines and sha16, and that line never enters the log
    # itself (a log cannot carry its own sha16).
    # R3396: 33 -> 39. AC-CHF1..AC-CHF6 (pre-registered in the R3395 board
    # PIN row) are now arms over the ninth face the CEO page carries, so the
    # announced count moved with them.
    ("ledger-monthly-faces-preview", os.path.join(
        "ledger", "test_monthly_faces_preview.py"), 39),
    # R2102 attention digest on the same report generator: the
    # statement-shaped R2101 page now opens with an ordered operator
    # to-do list derived from the faces (seller inbox debt, sold-out
    # shelves, negative settlement months) plus a machine-readable
    # ASCII JSON sidecar, both pure read.
    ("ledger-apimarket-attention", os.path.join(
        "ledger", "test_apimarket_report_attention.py"), 9),
    # R2103 machine-readable contract on the same report generator: the
    # versioned ASCII envelope (schema_version/report/attention) wraps
    # the same collect() dict the page consumes and lands atomically, so
    # automation gets a stable shape instead of scraping HTML.
    # R2882 wide-leg finding: AC-AMJ9/AC-AMJ10 landed at R2869 but this row
    # still said 8, so the battery under-reported this suite by two criteria
    # until the ledger- family leg named the undeclared 10!=8 by name.
    ("ledger-apimarket-reportjson", os.path.join(
        "ledger", "test_apimarket_report_json.py"), 10),
    # R2106 resident workbench on the same report generator: every buyer
    # block now reads the two newest resident faces (rating-debt queue
    # and watch alert feed) on every collect, with the additive schema
    # bump 1 -> 2 and a legacy-dict degrade path.
    ("ledger-apimarket-reportworkbench", os.path.join(
        "ledger", "test_apimarket_report_workbench.py"), 8),
    # apimarket buyer watch alert feed - the resident-side events of
    # the R2086 watchlist (price move / sold out / retired), derived
    # from the price-at-watch seam.
    ("ledger-apimarket-watchalerts", os.path.join(
        "ledger", "test_apimarket_watchalerts.py"), 8),
    # R2183 buyer watchlist budget: live watches rolled into a spend
    # reading with one bucket per row (purchased > delisted > sold_out
    # > buyable) and savings that never net a rise against a drop.
    ("ledger-apimarket-watchbudget", os.path.join(
        "ledger", "test_apimarket_watchbudget.py"), 8),
    # R2107 public activity feed: eleven append-only event families
    # merged into one ordered, windowable, kind-filterable stream.
    ("ledger-apimarket-marketfeed", os.path.join(
        "ledger", "test_apimarket_marketfeed.py"), 8),
    # R2113 per-listing filter on that feed: listing_id narrows the same
    # stream to one shelf, and every dossier block now carries the
    # listing's own activity tail (schema 6 -> 7 additive).
    ("ledger-apimarket-feedlisting", os.path.join(
        "ledger", "test_apimarket_marketfeed_listing.py"), 8),
    # R2139 seller dimension on that feed: dev_account narrows the same
    # stream to the shelves ONE seller owns, so a seller reads a single
    # timeline of their own events instead of merging N per-listing
    # answers by hand; the envelope echoes the filter only when given.
    ("ledger-apimarket-feeddev", os.path.join(
        "ledger", "test_apimarket_feeddev.py"), 8),
    # R2108 activity section on the report generator: the R2107 feed now
    # has a consumer - every collect reads the newest FEED_LIMIT events
    # into an activity block, the page renders them, and the JSON
    # contract moves 2 -> 3 additively.
    ("ledger-apimarket-activity", os.path.join(
        "ledger", "test_apimarket_report_activity.py"), 8),
    # R2109 listing dossiers on the report generator: the seven
    # per-listing history faces (view / lifecycle / price / metadata /
    # supply / ratings / replies) now have a consumer - every collect
    # reads them for every listing the market holds, live or retired,
    # and the JSON contract moves 3 -> 4 additively.
    ("ledger-apimarket-reportdossier", os.path.join(
        "ledger", "test_apimarket_report_dossier.py"), 8),
    # R2110 buyer history on the report generator: library, watchlist,
    # refund provenance and rating history finally have a consumer, and
    # the rating rows expose rating_id so the history face is reachable;
    # the JSON contract moves 4 -> 5 additively.
    ("ledger-apimarket-buyerhistory", os.path.join(
        "ledger", "test_apimarket_report_buyerhistory.py"), 8),
    # R2111 market-wide refund register: one row set answers the
    # operator refund question (window + seller + listing filters,
    # month/developer/row groupings, exact money conservation) and the
    # settlement report renders it; the JSON contract moves 5 -> 6
    # additively.
    ("ledger-apimarket-refundregister", os.path.join(
        "ledger", "test_apimarket_report_refundregister.py"), 8),
    # R2105 buyer-side rating-debt queue: the mirror of the R2096
    # seller inbox - only the purchases still awaiting a rating,
    # oldest debt first, with the refund precedence pinned.
    ("ledger-apimarket-buyertodo", os.path.join(
        "ledger", "test_apimarket_buyertodo.py"), 8),
    # R2116 seller demand block on the settlement report: the last read
    # face without a block consumer now renders one table per seller
    # (live watchers, net conversions, retired shelves kept) and the
    # JSON schema moves 8 -> 9 additively.
    ("ledger-apimarket-reportdemand", os.path.join(
        "ledger", "test_apimarket_report_demand.py"), 8),
    # R2125 distribution-duty block on the settlement report: the R2124
    # review queue and public-display envelopes plus the derived
    # undisclosed-seller gaps, so the JSON schema moves 14 -> 15
    # additively.
    ("ledger-apimarket-reportduty", os.path.join(
        "ledger", "test_apimarket_report_duty.py"), 8),
    # R2134 post-sale claim block on the settlement report: api_claims
    # had no consumer at all, so the operator page now carries the
    # market-wide claim envelope plus a claim_debt attention family and
    # the JSON schema moves 16 -> 17 additively.
    ("ledger-apimarket-reportclaims", os.path.join(
        "ledger", "test_apimarket_report_claims.py"), 8),
    # R2613 birth-site repair: the claim block suite nested the heavy
    # refund-register child (already a battery row with its own 900s
    # override) and lost the 600s cap inside the R2612 battery, so the
    # nesting was bounded to the two cheap children and the heavy
    # coverage is proved by its registration on this runner. Six
    # criteria pinned on the R2613 board row BEFORE the code.
    ("ledger-apimarket-reportclaims-nesting", os.path.join(
        "ledger", "test_apimarket_report_claims_nesting.py"), 6),
    # R2135 single-purchase dossier (api_purchase_dossier): one trade's
    # whole story behind one party-gated read face, because a support
    # ticket or a settlement dispute had to be assembled by hand from
    # api_library + api_refund + api_claims + the ledger statements.
    ("ledger-apimarket-purchasedossier", os.path.join(
        "ledger", "test_apimarket_purchasedossier.py"), 8),
    # R2138 seller unified duty queue (api_seller_todo): the four
    # seller obligations each lived on their own face (unanswered
    # ratings, unanswered questions, the claim queue and the R2137
    # disputed state), so a seller with N listings had to open four
    # faces and merge them by hand. This is the buyer-side
    # api_buyer_todo mirror.
    ("ledger-apimarket-sellertodo", os.path.join(
        "ledger", "test_apimarket_sellertodo.py"), 8),
    # R2140 buyer post-sale decision queue (api_buyer_claim_todo): the
    # claim thread became two-way across R2129..R2137, but the ball
    # only changed hands silently - R2138 had to state that an
    # answered claim with no note stays out of the SELLER queue
    # "because the ball is with the buyer", and nothing told the
    # buyer. Five disjoint states with pinned precedence, only the
    # needs_decision rows queued, pushed from the append-only tables.
    ("ledger-apimarket-buyerclaimtodo", os.path.join(
        "ledger", "test_apimarket_buyerclaimtodo.py"), 8),
    # R2136 provider identity revision leg (revise_provider /
    # api_provider_history): register_provider was write-once per
    # developer while the unified social credit code is the published
    # disclosure field, so one wrong character was a permanent
    # mis-disclosure. Append-only revisions behind one effective-value
    # seam keep the identity and public display faces byte-identical
    # until a revision exists.
    ("ledger-apimarket-providerrev", os.path.join(
        "ledger", "test_apimarket_providerrev.py"), 8),
    # R2117 seller-side rating quality scorecard (api_seller_quality):
    # star distribution, reply coverage and one quality row per shelf,
    # wired into every seller block plus a quality_risk attention
    # family, so the JSON schema moves 9 -> 10 additively.
    ("ledger-apimarket-sellerquality", os.path.join(
        "ledger", "test_apimarket_sellerquality.py"), 8),
    # R2118 pre-purchase Q&A (ask_question / answer_question /
    # api_listing_qna / api_seller_questions): the ask and answer
    # doors, the public listing thread and the seller open-question
    # queue, wired into every seller block plus a question_debt
    # attention family, so the JSON schema moves 10 -> 11 additively.
    ("ledger-apimarket-qna", os.path.join(
        "ledger", "test_apimarket_qna.py"), 8),
    # R2119 buyer-side question history (api_buyer_questions): the
    # asking side gets the merged view the seller side already had,
    # wired into every buyer block plus a my-questions table, so the
    # JSON schema moves 11 -> 12 additively.
    ("ledger-apimarket-buyerquestions", os.path.join(
        "ledger", "test_apimarket_buyerquestions.py"), 8),
    # R2120 seller-side answered-question ledger (api_seller_answers):
    # the proving side of the Q&A service - what was answered, what was
    # said, and how long each buyer waited - wired into every seller
    # block plus an answered-questions table, so the JSON schema moves
    # 12 -> 13 additively.
    ("ledger-apimarket-selleranswers", os.path.join(
        "ledger", "test_apimarket_selleranswers.py"), 8),
    # R2145 answer-revision leg: answer_question was write-once while
    # every other commodity axis grew a remedy door; one append-only
    # revision table plus a single effective-text seam shared by the
    # three public Q&A read faces.
    ("ledger-apimarket-answerrev", os.path.join(
        "ledger", "test_apimarket_answerrev.py"), 8),
    # R2147 category-revision leg: the last write-once declaration on
    # the listing row gets an append-only remedy door plus one
    # effective-bucket seam shared by the catalog, demand, discovery
    # filter and competitive bucket, and a history face.
    ("ledger-apimarket-categoryrev", os.path.join(
        "ledger", "test_apimarket_categoryrev.py"), 8),
    # R2124 distribution-duty faces: provider real-name registration
    # (append-only, one row per developer), the public display layer
    # (registered name plus unified social credit code shown per live
    # listing, unregistered shown honestly) and the review refusal
    # gate with its pending queue.
    ("ledger-apimarket-provideridentity", os.path.join(
        "ledger", "test_apimarket_provideridentity.py"), 8),
    # R2121 slow-answer attention family: the seller-side answered
    # ledger already measured the wait, so the digest surfaces a reply
    # older than one day as a sortable operator to-do item; the JSON
    # schema moves 13 -> 14 additively.
    ("ledger-apimarket-reportslowanswer", os.path.join(
        "ledger", "test_apimarket_report_slowanswer.py"), 8),
    # R2122 settlement CSV bundle: the market / seller / buyer month
    # tables projected from the same collect() dict as three pinned
    # RFC4180 files (LF, atomic write), with the HTML and JSON artifacts
    # unchanged (CSV_SCHEMA=1, REPORT_SCHEMA stays 14).
    ("ledger-apimarket-settlementcsv", os.path.join(
        "ledger", "test_apimarket_settlement_csv.py"), 8),
    # R2114 source-anchored decisions watermark v2 (D-20261025-08): the
    # four-tuple {repo, commit_sha, blob_bytes, sha256} plus a
    # reproducible fetch command, with the pinned comparison order and
    # a stale source that never advances the watermark.
    ("os-decwatermark", os.path.join(
        "..", "os", "test_dec_watermark.py"), 8),
    # R1947 effects persist seat of the R1886 family: two-piece
    # restart (the face rides the same ledger.db with its own
    # connection), byte-identical read replay across credits and
    # effects views for three accounts + four balances, nine
    # restart-surviving gate probes, post-restart continuation
    # where pre-restart credits keep serving new uses and a fresh
    # purchase->use chain lands on a new account, three-lane
    # frozen faces (R1947 first-run erratum: continuation-consumed
    # credits freeze identity columns with asserted transition) +
    # idempotent replay gates, pure-read law, third instance
    # stability (AC-EFP1..EFP7 pre-registered in
    # state/queue/tech.md).
    ("ledger-effects-persist", os.path.join(
        "ledger", "test_effects_persist.py"), 7),
    # honorcert cross-restart persist window (R1948): three-piece
    # restart world, incremental heal + permanent-certificate law,
    # replay gates, pure-read law, third instance stability
    # (AC-HCP1..HCP7 pre-registered in state/queue/tech.md).
    ("ledger-honorcert-persist", os.path.join(
        "ledger", "test_honorcert_persist.py"), 7),
    # honor yearbook cross-restart persist window (R1981): the
    # yearbook seat of the R1948 honorcert persist family -
    # pinned anchor + byte-identical restart replay on both
    # years + live continuation (board move heal + off-slice
    # permanence + cross-year isolation) + gate survival +
    # pure-read law + third instance stability (AC-HYP1..HYP6
    # pre-registered in state/queue/explore.md).
    ("ledger-honorcert-yearbookpersist", os.path.join(
        "ledger", "test_honorcert_yearbook_persist.py"), 6),
    # multi-year combined yearbook read window (R2007): the
    # honorcert yearbooks_combined face - ascending year-axis
    # canonicalization, duplicate/shape front door before any
    # read, single-source derivation from honor_yearbook with
    # one outer-riding disclaimer, cross-year distinct-account
    # totals, honest empty envelope, live recompute isolation,
    # pure-read law (AC-HYM1..HYM7 pre-registered in
    # state/queue/explore.md).
    ("ledger-honorcert-multiyear", os.path.join(
        "ledger", "test_honorcert_multiyear.py"), 7),
    # multi-year combined yearbook cross-restart persist window
    # (R2025): the yearbooks_combined seat of the persist family
    # - three-piece close/rebuild on the same two dbs replays
    # the scrambled-request combined envelope byte-identical,
    # post-restart 2026/2027 block live continuation with the
    # permanent-certificate and cross-read isolation laws, the
    # front-door gate surviving the restart with zero
    # referenced-face calls, zero-token pure-read law (AC-HYCP1..
    # HYCP7 pre-registered in state/queue/explore.md).
    ("ledger-honorcert-yearbookspersist", os.path.join(
        "ledger", "test_honorcert_yearbooks_persist.py"), 7),
    # multi-year combined yearbook subset-axis semantics window
    # (R2026): the yearbooks_combined request-family hardening -
    # strictly descending full-set canonicalization, single-year /
    # two-year / all-empty-years request families, same-year-set
    # multi-form folding (list/tuple/scrambled/set/frozenset/
    # generator all byte-identical), single-source cross over the
    # whole family, zero-token pure-read law (AC-HYS1..HYS7
    # pre-registered in state/queue/explore.md).
    ("ledger-honorcert-yearbooksubsetaxis", os.path.join(
        "ledger", "test_honorcert_yearbook_subsetaxis.py"), 7),
    # honorcert yearbook zero-earn boundary cross-restart window
    # (R2027): a real product-path world where the ledger and
    # collectibles domains hold data (four ensured accounts, two
    # registered behaviors, one festival-namespace certificate)
    # while the earn axis is empty returns an honest empty
    # combined envelope across the request family, survives the
    # three-piece stack restart byte-identical, keeps every
    # front-door gate enforcing before any referenced read, and
    # continues with zero phantom after the restart's first earn
    # and first grant (festival certificate never leaks into a
    # block; re-grant idempotent) (AC-HYZB1..HYZB7
    # pre-registered in state/queue/explore.md).
    ("ledger-honorcert-yearbook-zeroboundary", os.path.join(
        "ledger", "test_honorcert_yearbook_zeroboundarypersist.py"),
     7),
    # honorcert yearbook zero-earn boundary gate-family
    # cross-restart same-code window (R2028): the 14-probe
    # front-door rejection battery (the R2027 AC-HYZB2 probe
    # face) rejects with the identical code vector on the
    # pre-close instance and on both full-stack restart
    # instances, the counting wrapper keeps its per-instance
    # 0/1 call semantics, the empty-board grant probe returns
    # the same granted=0 receipt on every instance with zero
    # phantom awards, the honest empty envelope stays
    # byte-identical across the whole window, and the window is
    # zero-token end to end (AC-HYZG1..HYZG7 pre-registered in
    # state/queue/explore.md).
    ("ledger-honorcert-yearbook-zeroboundarygate", os.path.join(
        "ledger",
        "test_honorcert_yearbook_zeroboundarygatepersist.py"), 7),
    # honorcert grant idempotency axis + top_n gate-family
    # cross-restart same-code window (R2029): on a positive-earn
    # world the already-granted idempotency gate converges every
    # replayed honoree to "already" with zero new rows and that
    # convergence survives both full-stack restarts (the
    # duplicate law lives in the collectibles domain), the
    # post-restart incremental heal re-grants exactly the new
    # board head while a demoted member keeps the yearbook row
    # (certificate permanence x on-board derivation), and the
    # 8-probe top_n cap-boundary battery (bad year, six bad
    # top_n forms, blank item_id) rejects with the identical
    # code vector on all three instances before any referenced
    # honor_board call lands (AC-HYGG1..HYGG7 pre-registered in
    # state/queue/explore.md).
    # grant slice-width axis on the already-granted honor world
    # (R2074): a narrower re-run (top_n=1) leaves the row set and
    # the certify flags untouched while alice keeps her permanent
    # certificate, a wider re-run (top_n=4) grants exactly the two
    # untouched members, an out-of-range top_n=9 CLAMPS to board
    # length instead of rejecting, a replay with a different
    # item_id keeps the first-grant award, the eight-form front-door
    # battery stays orthogonal to the idempotency axis (row set
    # constant around the batch), and both width forms replay
    # byte-identical across two full-stack restarts
    # (AC-HYGW1..HYGW8 pre-registered in state/queue/explore.md).
    ("ledger-honorcert-grantwidthworld", os.path.join(
        "ledger", "test_honorcert_grantwidthworld.py"), 8),
    # R2075 liveroom open-session minor-guard front-door law: the cheap
    # doors reject before the guard while the three guard-bearing forms
    # reach check_live once each, a refused session id stays unused, the
    # minor live ban survives two full-stack restarts and a guard-free
    # face keeps the old behaviour (AC-LGM1..AC-LGM8 pre-registered).
    ("liveroom-minorguard-persist", os.path.join(
        "liveroom", "test_liveroom_minorguard_persist.py"), 8),
    ("ledger-honorcert-grantgate-persist", os.path.join(
        "ledger", "test_honorcert_grantgatepersist.py"), 7),
    # studio cross-restart persist window (R1949): three-piece
    # restart world (registry + venue occupancy + ledger), twelve
    # restart-surviving gates, renewal advance booking, frozen
    # prefix rows, pure-read law, third instance stability
    # (AC-STP1..STP7 pre-registered in state/queue/tech.md).
    ("ledger-studio-persist", os.path.join(
        "ledger", "test_studio_persist.py"), 7),
    # R1950 showroom persist seat of the R1886 family: four-piece
    # restart world (ledger + venue + ads + showroom face, the
    # bundle granted only through the two referenced products'
    # public APIs), byte-identical read replay across all six
    # showroom read faces + carousel/occupancy faces, twelve
    # restart-surviving gate probes, post-restart continuation
    # (fresh-enterprise first contract + same-package third-window
    # renewal), frozen prefix rows + dup-pkg replay gate, pure-read
    # law, third instance stability (AC-SHWP1..SHWP7
    # pre-registered in state/queue/tech.md).
    ("ledger-showroom-persist", os.path.join(
        "ledger", "test_showroom_persist.py"), 7),
    # R1951 tmarket persist seat of the R1886 family: three-piece
    # restart world (ledger + gate + tmarket face; the content
    # gate is the lobby SecGate product re-wired on every
    # reopen), the full read battery (four template views +
    # market/rating/sales faces + six balances) replays
    # byte-identical, eleven restart-surviving gate probes
    # (fail-closed, zero rows, zero charge), post-restart
    # continuation (fresh creator publish + two purchases + a new
    # rating), frozen immutable anchor rows + replay gates,
    # pure-read law, third instance stability (AC-TMP1..TMP7
    # pre-registered in state/queue/tech.md).
    ("ledger-tmarket-persist", os.path.join(
        "ledger", "test_tmarket_persist.py"), 7),
    # R1952 festival persist seat (R1886 family, R1947 seed):
    # cross-restart window for the solar-term / festival
    # limited-event face - three-instance world on the real
    # product path (Ledger + CollectiblesFace + FestivalFace),
    # full read battery (event views / schedule-window listings /
    # per-event purchase boards / five collection faces / six
    # balances) replays byte-identical, eleven restart-surviving
    # gate probes (fail-closed, zero rows, zero charge, incl the
    # collectibles UNIQUE backstop E_CL_DUP re-probe),
    # post-restart continuation (fresh event registration + two
    # new first-purchases granting new commemorative certificates),
    # frozen immutable anchor rows + replay gates, pure-read law,
    # third instance stability (AC-FCP1..FCP7 pre-registered in
    # state/queue/tech.md).
    ("ledger-festival-persist", os.path.join(
        "ledger", "test_festival_persist.py"), 7),
    # R1953 sistercity persist seat (R1886 family, R1948 seed):
    # cross-restart window for the sister-city cross-city visit
    # face - two-piece restart world on the real product path
    # (Ledger + SisterCityFace; the four twin tables carry all
    # persistence, the embedded settlement chain is in-memory by
    # design and manifests persist as twin_settlements rows),
    # full read battery (three twin views + four schedule-window
    # listings + two audit boards + six balances) replays
    # byte-identical, thirteen restart-surviving gate probes
    # (fail-closed, zero rows, zero charge, incl the persisted
    # settlement replay gate E_SC_SETTLED and the no-disclaimer
    # constructor gate), post-restart continuation (fresh twin
    # registration + new visit pass + new exposure booking +
    # fresh-chain window settle), frozen immutable anchor rows +
    # replay gates, pure-read law, third instance stability
    # (AC-SCP1..SCP7 pre-registered in state/queue/tech.md).
    ("ledger-sistercity-persist", os.path.join(
        "ledger", "test_sistercity_persist.py"), 7),
    # R1959 growth-archive persist seat (R1886 family, R1954
    # seed): cross-restart window for the resident growth-archive
    # subscription face - two-piece restart world on the real
    # product path (Ledger + GrowthArchiveFace; two-month
    # two-buyer subscriptions each binding exactly one real
    # spend tx, append-only supply events), full four-element
    # read battery (two month pages + per-account subscription
    # views + residents census + compliance, stdout-safe
    # projections keeping subscribed_utc and spend tx ids
    # in-db-only) replays byte-identical, seven restart-surviving
    # gate probes (fail-closed, zero rows, zero charge),
    # post-restart continuation (new 2099-03 city_story event +
    # third-month subscription + new-resident subscription with
    # the 2099-01 page frozen byte-identical = in-month window
    # isolation), frozen anchor rows + dup-before-spend replay
    # gate, pure-read law, third instance stability
    # (AC-GAP1..GAP7 pre-registered in state/queue/tech.md).
    ("ledger-growth-archive-persist", os.path.join(
        "ledger", "test_growth_archive_persist.py"), 7),
    # R1960 refund-recovery persist seat (R1886 family, R1955
    # reseed claim): wired instant-converged world across three
    # restarts - five-face snapshot byte-identity, deterministic
    # audit-key re-entry convergence (zero duplicates), fresh
    # wired refund on the restarted instance with named-face
    # zero-drift, pure-read law, second-restart stability.
    ("member-refund-recovery-persist", os.path.join(
        "member", "test_refund_recovery_persist.py"), 7),
    # R1962 reminder authorization + read-face family persist seat
    # (R1886 family, R1959 reseed claim): grant journal / budget
    # arithmetic / idempotency keys / W10 dual-timepoint faces /
    # due-scan re-entry across two full close-reopen restarts -
    # six-face snapshot byte-identity both faces, budget arithmetic
    # continues post-restart (once exhaustion + fresh grant
    # activation), daily-cap counting crosses restart then clears on
    # day roll, untouched-avatar zero-drift, pure-read law (reminder
    # module performs zero member.db writes), second-restart terminal
    # state byte-identical (AC-RMP1..RMP7 pre-registered in
    # state/queue/tech.md).
    ("member-reminder-persist", os.path.join(
        "member", "test_reminder_persist.py"), 7),
    # pay-reconcile-persist (R1963 claim, R1964 takeover closeout):
    # the CLI reconcile scanner re-derives its whole verdict from the
    # three on-disk databases, so closing every writer face and
    # reopening fresh instances on the same databases must reproduce
    # the CLI scan byte-for-byte; tamper probes (dangling revoke /
    # dead-account sent) fail with the same naming before and after
    # the restart; a post-restart grant recomputes the scan (zero
    # cache) while pre-restart rows stay frozen (notify tables
    # untouched); the scanner is pure-read (AC-PRC1..PRC7
    # pre-registered in state/queue/tech.md).
    ("pay-reconcile-persist", os.path.join(
        "pay", "test_pay_reconcile_persist.py"), 7),
    # pay-sweep-persist (R1965 claim): the timeout-close sweep is a
    # durability seam - closed-by-timeout orders, drained-window
    # idempotency, the closed-rebuy bucket law and the grant read
    # faces survive a close -> reopen on the same databases
    # byte-identically; a live sweep after the restart closes only
    # in-window rows while every pre-restart row stays frozen
    # (append-only prefix law); the read battery is pure and
    # double-run stable across two restarts (AC-SWP1..SWP7
    # pre-registered in state/queue/tech.md).
    ("pay-sweep-persist", os.path.join(
        "pay", "test_pay_sweep_persist.py"), 7),
    # lobby-persist (R1966 claim): the two lobby board read faces
    # already carry their close -> reopen persist example in-book
    # (R1891 at the store level, R1915 at the protocol level); this
    # suite pins the residual EventStore read faces - count(where),
    # census_lookup, export_day - plus the import_census whole-table
    # refresh semantics and the content-addressed append dedup gate,
    # byte-identical across a close -> reopen on the same database;
    # post-restart real-path appends re-derive the counts (zero
    # cache) while pre-restart rows and old-day exports stay frozen
    # (AC-LBP1..AC-LBP7 pre-registered in state/queue/tech.md).
    ("lobby-persist", os.path.join(
        "lobby", "test_lobby_persist.py"), 7),
    # R1977 civic behavior distribution read face: registry-driven
    # per-behavior aggregation over the earn ledger - every
    # registered behavior appears exactly once, zero-earn
    # behaviors keep honest zero rows (the registry is the
    # row-set authority; dormant behaviors stay visible); per-row
    # events / total_points / participants / last_day with the
    # registry echo (title, points_per_event, ai_label); pure
    # read (zero writes), deterministic order total_points DESC,
    # events DESC, behavior_id ASC; cross-source recount from
    # points_view streams; counts-vs-tokens isolation inherited
    # structurally (constructor takes no ledger reference)
    # (AC-CVD1..CVD6 pre-registered in state/queue/explore.md).
    ("civic-behavior-distribution",
     os.path.join("ledger", "test_civic_distribution.py"), 6),
    # R1983 showcase stats board: registry-keyed pure-read
    # per-showcase place/retract event count aggregation with the
    # derived displayed-now column; dense over the showcase
    # registry (zero-event window shows honest zeros, zero
    # registration shows an honest empty board); net-flow identity
    # displayed_now == places - retracts per row; decisive order
    # places DESC, retracts DESC, showcase_id ASC; pure read with
    # cross-face reconciliation against showcase_view
    # (AC-SSB1..AC-SSB7 pre-registered in state/queue/explore.md).
    ("ledger-showcase-stats",
     os.path.join("ledger", "test_showcase_stats.py"), 7),
    # R1984 explore-queue FIFO-head claim (R1982 reseed row): the
    # dataset-subscription coverage board across a two-piece restart
    # (face close + ledger close -> new stack over the same db
    # paths): anchor world with the same-account multi-window
    # household-dedup law and an honest zero-subscription row,
    # board byte identity across restart, post-restart live
    # continuation (new subscription/registration/delivery on the
    # board face), stable gate codes, append-only frozen row
    # prefixes with the bound spend-tx SQL cross, pure-read law,
    # third-instance sequential identity
    # (AC-COVP1..AC-COVP7 pre-registered in state/queue/explore.md).
    ("ledger-coverageboard-persist",
     os.path.join("ledger", "test_coverage_board_persist.py"), 7),
    # R1985 explore-queue FIFO-head claim (R1984 reseed row): the
    # dataset-subscription coverage board month-window read face
    # (R1826/R1888 window-parameterization family law): default
    # window=None full-window byte-identical zero drift, explicit
    # YYYY-MM window slices each row family by its own record-time
    # provenance stamp (subscriptions by subscribed_utc, deliveries
    # by delivered_utc - the period window never decides the board
    # month), honest dense zero rows inside a window, all-zero
    # honest-empty month, additive window envelope key, malformed
    # window fail-closed, cross-restart battery byte identity,
    # pure-read law, frozen-schema anchor
    # (AC-CVW1..AC-CVW7 pre-registered in state/queue/explore.md).
    ("ledger-coverageboard-window",
     os.path.join("ledger", "test_coverage_board_window.py"), 7),
    # R2008 explore-queue claim (coverage_board R1982/R1985
    # window reseed): dual-window combined board - the default
    # full-window board and the explicit month-window board in
    # one envelope (single derivation source via live
    # coverage_board delegations, window gate fail-closed
    # before any read, E_DSB_BAD_WINDOW family, provenance
    # separation probe, dense zero rows inside a window,
    # pure-read law, zero-cache liveness)
    # (AC-CVDB1..AC-CVDB7 pre-registered in
    # state/queue/explore.md).
    ("ledger-datasub-coveragedual", os.path.join(
        "ledger", "test_datasub_coveragedual.py"), 7),
    # R2009 explore-queue claim (coverage_board_dual R2008 seed
    # persist sibling): the dual-window combined coverage board
    # across a full-stack restart - byte-identical dual battery
    # replay, gate zero-drift, post-restart dual-zone continuation
    # (AC-CVDBP1..AC-CVDBP7 pre-registered in
    # state/queue/explore.md).
    ("ledger-datasub-coveragedualpersist", os.path.join(
        "ledger", "test_datasub_coveragedualpersist.py"), 7),
    # R2030 explore-queue claim (the R2009 reseed month-roll
    # seat): cross-month recorded world, the roll-moment
    # freeze law, month-diff telescoping, two restarts
    # (AC-CVMR1..AC-CVMR7 pre-registered in
    # state/queue/explore.md).
    ("ledger-datasub-coveragemonthroll", os.path.join(
        "ledger", "test_datasub_coveragemonthroll.py"), 7),
    # R2066 explore-queue claim (the R2030 month-roll seat
    # successor): the coverage bad-window gate family across
    # three instances - the ordered ten-form probe vector
    # (seven dual + three board) answers the single family code,
    # the dual-face reject performs zero coverage_board
    # delegations while each board probe lands exactly one,
    # probe batches leave world digests constant, interleaved
    # sequencing proves no latching gate and the post-battery
    # write path stays alive (AC-CVGG1..AC-CVGG8 pre-registered
    # in state/queue/explore.md).
    ("ledger-datasub-coveragegatepersist", os.path.join(
        "ledger", "test_datasub_coveragegatepersist.py"), 8),
    # R1987 explore-queue claim (stats_board R1983 seed sibling
    # gap): the per-showcase statistics board across a full-stack
    # restart (face close -> ledger close -> fresh ledger +
    # stateless gate + fresh face on the same db paths): pre-close
    # board bytes re-derived identically by the reopened face;
    # post-restart place/retract recompute zero-cache with
    # untouched rows frozen; cross-window re-place continuation
    # reconciles with showcase_view; third-instance dual-live
    # sequential identity; pure-read law; the board rows carry no
    # time-derived fields so no clock patch is needed
    # (AC-SSBP1..AC-SSBP7 pre-registered in state/queue/explore.md).
    ("ledger-statsboard-persist",
     os.path.join("ledger", "test_stats_board_persist.py"), 7),
    # R1988 explore-queue claim (stats_board cap-window tail read):
    # limit=0 default keeps the two-key envelope byte-identical;
    # a positive limit is a decisive-order tail slice with an
    # honest overflow block (total carries the full registry
    # count, never the truncated one); the limit gate fires
    # before any read
    # (AC-SST1..AC-SST7 pre-registered in state/queue/explore.md).
    ("ledger-showcase-statslimit",
     os.path.join("ledger", "test_showcase_statslimit.py"), 7),
    # R1989 stats_board dual-window combined board: default
    # full-window + explicit capped-window side by side in one
    # envelope (single derivation source; R1974 single-envelope
    # law applied to the R1988 cap-window family)
    # (AC-SSD1..AC-SSD7 pre-registered in state/queue/explore.md).
    ("ledger-showcase-statsdual",
     os.path.join("ledger", "test_showcase_statsdual.py"), 7),
    # R1990 stats_board dual-window cross-restart persistence
    # example: full-stack close -> rebuild on the same paths,
    # dual family byte-identical, post-restart registration and
    # place/retract activity recompute from disk state alone
    # (persist family R1889/R1900/R1902; third-instance
    # stability; pure-read law under restart)
    # (AC-SSDP1..AC-SSDP7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-statsdual-persist",
     os.path.join("ledger", "test_showcase_statsdualpersist.py"), 7),
    # R1992 showcase stats cap-window cross-restart persistence:
    # the R1988 cap face (tail-window slice + honest overflow
    # block) across a full-stack instance restart - byte identity
    # of the cap family {1,2,50} + default full read, post-restart
    # registration total continuation with tail slide and old-row
    # freeze, post-restart activity zero-cache recompute, third
    # instance stability, pure-read law, hygiene (suite-only).
    # (AC-SSTP1..AC-SSTP7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-statscap-persist",
     os.path.join("ledger", "test_showcase_statscappersist.py"), 7),
    # R2010 explore-queue FIFO head claim (R1992 reseed row):
    # showcase stats_board zero-registry boundary world
    # cross-restart example - the three faces (default board,
    # cap-window tail read, dual combined board) keep honest
    # empty envelopes byte-identical across a full-stack
    # restart, bad-limit gates fire before any read, the
    # post-restart first registration + first place continue
    # all three faces with zero phantom rows, third instance
    # stability, pure-read law, hygiene (suite-only).
    # (AC-SSZB1..AC-SSZB7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-statsboundary-persist",
     os.path.join("ledger",
                   "test_showcase_statsboundarypersist.py"), 7),
    # R2035 explore-queue FIFO head claim (R2010 reseed row):
    # showcase stats_board bad-argument gate family
    # cross-restart same-code example - the 21-probe battery
    # (5 default limit forms + 6 dual limit forms + 9 window
    # forms + the dual-bad order probe) rejects with an
    # identical ordered code vector on instances one/two/three
    # across two full-stack restarts, zero side effects per
    # probe batch on the populated face, post-restart liveness,
    # pure-read law, hygiene (suite-only).
    # (AC-SGB1..AC-SGB7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-statsgatepersist",
     os.path.join("ledger",
                   "test_showcase_statsgatepersist.py"), 7),
    # R2036 explore-queue FIFO head claim (R2035 reseed row):
    # showcase_view_window bad-window gate family cross-restart
    # same-code - 15 bad window forms (non-str types incl. the
    # windowed-face None law, non-strict YYYY-MM shapes) plus
    # the window-before-showcase order probe and the
    # good-window unknown-showcase probe reject with an
    # identical ordered code vector (16x E_SH_BAD_WINDOW + 1x
    # E_SH_UNKNOWN_SHOWCASE) on instances one/two/three across
    # two full-stack restarts, zero side effects per probe batch
    # on the populated face, post-restart liveness (real write
    # on a new showcase, cross-showcase read isolation),
    # pure-read law, hygiene (suite-only).
    # (AC-SVW1..AC-SVW7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-viewwindow-gatepersist",
     os.path.join("ledger",
                   "test_showcase_viewwindow_gatepersist.py"), 7),
    # R2038 explore-queue FIFO head claim (R2036 reseed row):
    # showcase_view_window month-window slice cross-restart
    # persistence example window - full-stack close -> reopen
    # window-scoped read family byte-identical, post-restart
    # new place / new retract window liveness (the record-time
    # month law, months derived from stored events - zero wall
    # clock), cross-showcase write isolation, pure-read law,
    # third instance, hygiene (suite-only).
    # (AC-SVWP1..AC-SVWP7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-viewwindow-persist",
     os.path.join("ledger",
                   "test_showcase_viewwindow_persist.py"), 7),
    # R2067 explore-queue FIFO head claim (R2038 reseed row):
    # showcase window-view re-place bounce across restart - the
    # retracted world (empty window reads, full append-only
    # chronicle) persists byte-identically, post-restart re-place
    # bounce returns the item to the all-time view, its
    # record-month window view and the tour, a second
    # retract -> re-place cycle repeats the bounce, the
    # untouched showcase stays byte-frozen, the bounce final
    # state crosses a second restart onto a third instance,
    # gate codes stay stable across restarts, pure-read law,
    # hygiene (suite-only).
    # (AC-SVRP1..AC-SVRP7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-viewwindow-replacepersist",
     os.path.join("ledger",
                   "test_showcase_viewwindow_replacepersist.py"), 7),
    # R1995 explore-queue FIFO head claim (R1968 reseed row):
    # proposal progress_board cross-restart persistence example
    # window - full-stack close -> reopen byte-identical board
    # (dense registry axis, rounded-progress sort, mirror-SQL
    # third path), restart-surviving gates same-code, new
    # signature liveness (zero-cache recompute), threshold
    # crossing + overshoot saturation post-restart (memorial
    # first-award and honest overshoot count), new registration
    # dense row, third instance, pure-read law
    # (AC-PBP1..AC-PBP7 pre-registered in
    # state/queue/explore.md).
        ("ledger-proposal-progresspersist",
         os.path.join("ledger",
                       "test_proposal_progresspersist.py"), 7),
        # R1997 explore-queue FIFO head claim (R1977 reseed row): civic
        # behavior distribution month-window read face - strict YYYY-MM
        # window slice (write-time strict day check makes the prefix
        # match exact), total cross-window separation both directions,
        # empty windows keep the registry-complete all-zero board,
        # default full-window call byte-identical with the pre-window
        # era (zero window key), explicit-window envelope carries the
        # window additively, default == sept+oct cross per behavior,
        # pure-read law + ast zero-write scan, schema/config pins
        # (AC-CVM1..CVM7 pre-registered in state/queue/explore.md).
        ("civic-behavior-monthwindow",
         os.path.join("ledger", "test_civic_monthwindow.py"), 7),
        # R1998 (takeover closeout): civic behavior month-window read
        # face cross-restart persistence example window - close -> same
        # db reopen five-form byte-identity, post-restart earn and
        # registry continuation, two-restart stability, pure-read law
        # plus hygiene (AC-CVMP1..CVMP7 pre-registered in the
        # state/queue/explore.md claim row before this code existed).
        ("civic-behavior-monthwindow-persist",
         os.path.join("ledger", "test_civic_monthwindow_persist.py"), 7),
        # R1999 explore-queue FIFO head claim (R1998 reseed row): civic
        # honor_board_competition month-window read face - strict
        # YYYY-MM window slice inside the year scope (year-window
        # coupling gate, fail-closed before any read), 1224
        # competition ranks inside the window (ties share the
        # minimum rank, next distinct skips, account_id ASC
        # tie-break with zero insertion-order keys), total
        # cross-window separation both directions, in-year empty
        # windows and far-year windows honest empty boards,
        # default full-year call byte-identical with the
        # pre-window era (zero window key, single-source
        # derivation over honor_board preserved), explicit-window
        # envelope carries the window additively, pure-read law +
        # ast zero-write scan, schema/config pins
        # (AC-HCW1..HCW7 pre-registered in state/queue/explore.md).
        ("civic-competition-monthwindow",
         os.path.join("ledger",
                      "test_civic_competition_monthwindow.py"), 7),
        # R2005 explore-queue FIFO head claim (R1999 reseed row):
        # civic honor_board_competition month-window read face
        # cross-restart persistence example window - close ->
        # new CivicPointsFace over the same civic.db: default
        # full-year + 2026-09/10/11/12 competition boards all
        # byte-identical (zero in-memory drift in the derived
        # 1224 face); post-restart earn recomputes the October
        # window zero-cache with the tie rank shifting 4 -> 5
        # while old windows stay byte-frozen; post-restart
        # behavior registration + November earns land the first
        # November content and dissolve the full-year tie
        # live; the gate family (year-window coupling, bad
        # window, bad year) rejects with identical codes across
        # the restart before any read, zero row side effects;
        # third-instance sequential reads byte-identical;
        # pure-read law + manual SQL + 1224 second-derivation
        # crosses; product sha256 pinned (suite-only round)
        # (AC-HCWP1..HCWP7 pre-registered in
        # state/queue/explore.md).
        ("civic-competition-monthwindow-persist",
         os.path.join("ledger",
                      "test_civic_competition_monthwindowpersist.py"), 7),
        # R2011 explore-queue FIFO head claim (R1995 reseed row):
        # proposal progress_board zero-registration boundary world
        # cross-restart example - both zero-param read faces
        # (progress_board + proposal_board) keep honest empty
        # envelopes byte-identical across a full-stack restart in
        # a boundary world (ledger domain populated, registry axis
        # empty), the write-side gate family fires before any
        # read, the post-restart first registration + first sign
        # chain continue the boards with zero phantom rows ending
        # on the threshold crossing where the memorial linkage
        # re-proves the collectibles dock reconnection; third
        # instance stability, pure-read law, hygiene (suite-only)
        # (AC-PBZB1..AC-PBZB7 pre-registered in
        # state/queue/explore.md).
        ("ledger-proposal-progressboundary-persist",
         os.path.join("ledger",
                      "test_proposal_progressboundarypersist.py"), 7),
    # R2015 explore-queue FIFO head claim (R1996 reseed row): the
    # per-showcase statistics board month-window read face
    # (R1888/R1998 window-parameterization family law): default
    # window=None full-window byte-identical zero drift, explicit
    # strict YYYY-MM window slices places/retracts by the
    # record-time law (substr(acted_utc, 1, 7)) and displayed_now
    # by the latest window-recorded event (_displayed_rows_window
    # law), earlier-month display stays off the later window,
    # straddle pair reads an honest in-window retract, eventless
    # month shows dense honest zeros, additive window envelope
    # key, window x cap orthogonality with the honest overflow
    # block, malformed window fail-closed after the limit gate,
    # pure-read law, hygiene
    # (AC-SSM1..AC-SSM7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-statsmonth",
     os.path.join("ledger", "test_showcase_statsmonth.py"), 7),
    # showcase stats month-window cross-restart persistence
    # (R2016): seven-form window read family byte-identical
    # across a full-stack close/reopen, post-restart current-month
    # real-path recompute and new-month direct-INSERT recompute,
    # gate family same-code on the restarted instance, third
    # instance stability, pure-read law, hygiene
    # (AC-SSMP1..AC-SSMP7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-statsmonth-persist",
     os.path.join("ledger",
                  "test_showcase_statsmonthpersist.py"), 7),
    # R2017 statsmonth zero-registry boundary world persist:
    # seven-form month-window family on an empty registry stays
    # honest-empty across a full-stack restart; gates fire
    # before any read on the empty world; first registration +
    # first current-month place continue every window form with
    # honest window splits, zero phantom rows
    # (AC-SSMZ1..AC-SSMZ7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-statsmonthboundary-persist",
     os.path.join(
         "ledger",
         "test_showcase_statsmonthboundarypersist.py"), 7),
    # R2018 showcase statsmonth post-retraction current-month
    # live-state cross-restart persistence example window: the
    # retract-state successor of the statsmonth family (R2016
    # place-state / R2017 zero-registration boundary already
    # in register): a current-month retraction through the
    # real path leaves the current-month window net-flow
    # identity displayed_now == places - retracts intact on
    # the place-first world shape, the earlier-month window
    # stays byte-frozen across the retraction, and the whole
    # eleven-form read family persists byte-identically
    # across two full-stack restarts (AC-SSMR1..AC-SSMR7
    # pre-registered in state/queue/explore.md).
    ("ledger-showcase-statsmonthretract-persist",
     os.path.join(
         "ledger",
         "test_showcase_statsmonthretractpersist.py"), 7),
    # R2019 showcase statsmonth post-retraction re-place
    # bounce-state cross-restart persistence example window:
    # the re-place successor of the statsmonth family (R2016
    # place-state / R2017 zero-registration boundary / R2018
    # retract-state already in register): after a current-month
    # retraction, re-placing the freed item through the real
    # path keeps the current-month window net-flow identity
    # displayed_now == places - retracts intact on the bounced
    # shape ({3,1,2}: 2 == 3 - 1), the new place event joins
    # the current-month window and continues the view/chronicle/
    # tour faces, the old-month window stays byte-frozen, and
    # the bounced live state persists byte-identically across
    # a second full-stack restart (AC-SSMRP1..AC-SSMRP7
    # pre-registered in state/queue/explore.md).
    ("ledger-showcase-statsmonthreplace-persist",
     os.path.join(
         "ledger",
         "test_showcase_statsmonthreplacepersist.py"), 7),
    # R2021 showcase statsmonth post-re-place re-retraction
    # live-state cross-restart persistence example window:
    # the re-retract successor of the statsmonth family
    # (R2016 place-state / R2017 zero-registration boundary /
    # R2018 retract-state / R2019 re-place bounce already in
    # register): after the re-place bounce, retracting the
    # re-placed item again through the real path keeps the
    # current-month window net-flow identity
    # displayed_now == places - retracts intact on the
    # re-retracted shape ({3,2,1}: 1 == 3 - 2), the
    # re-retract event joins the current-month window and
    # continues the view/chronicle/tour faces, the old-month
    # window stays byte-frozen, the not-displayed gate refuses
    # a further retraction, and the re-retracted live state
    # persists byte-identically across a second full-stack
    # restart (AC-SSMRR1..AC-SSMRR7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-statsmonth-rere-persist",
     os.path.join(
         "ledger",
         "test_showcase_statsmonthrerepersist.py"), 7),
    # R2043 explore-queue FIFO head claim (R2021 reseed row):
    # statsmonth family cross-month STRADDLE-pair net-flow
    # identity exception cross-restart persistence example -
    # the positive closure of the R2018/R2019 claim rulings
    # that kept straddle pairs out of those worlds: an item
    # placed in a previous month (R1730 fixture law) and
    # retracted through the real path in the current month
    # reads {0,1,0} in the current-month window where the
    # month-window identity displayed_now == places - retracts
    # honestly BREAKS (0 != 0 - 1) while the full board keeps
    # the per-row identity ({3,1,2}: 2 == 3 - 1); the
    # post-restart re-place closes the straddle into the
    # leading-retract variant {1,1,1} (1 != 1 - 1) with the
    # full board still holding per row ({4,1,3}: 3 == 4 - 1);
    # the old-month window stays byte-frozen, the
    # view/chronicle/tour faces continue, and both live states
    # persist byte-identically across two full-stack restarts.
    # (AC-SMST1..AC-SMST7 pre-registered in
    # state/queue/explore.md).
    ("ledger-showcase-statsmonth-straddle-persist",
     os.path.join(
         "ledger",
         "test_showcase_statsmonthstraddlepersist.py"), 7),
    # R2044 explore-queue FIFO head claim (R2043 reseed row):
    # statsmonth double-straddle pair exception-deepening
    # example - TWO previous-month fixture places retracted
    # through the real path in the current month read {0,2,0}
    # in the current-month window (0 != 0-2, the deepened
    # honest exception); after the restart the two freed
    # slots re-place one at a time: {1,2,1} (1 != 1-2, the
    # leading-retract multi-pair variant) then {2,2,2}
    # (2 != 2-2) - the closed-yet-still-broken terminal
    # shape: the window identity stays broken for straddle
    # rows even after full closure because the window can
    # never see the previous-month original places, while
    # the full board keeps the per-row identity at every
    # step ({3,2,1}, {4,2,2}, {5,2,3}).
    # (AC-SMDS1..AC-SMDS7 pre-registered in
    # state/queue/explore.md.)
    ("ledger-showcase-statsmonth-straddle2-persist",
     os.path.join(
         "ledger",
         "test_showcase_statsmonth_straddle2persist.py"), 7),
    # R2071 (criteria pre-registered in the explore-queue claim row
    # BEFORE this suite existed - honesty law; AC-SMTR1..AC-SMTR7):
    # the post-closure retract THIRD shape of the statsmonth
    # straddle family ({2,3,1} with the negative-rhs break, plus the
    # {3,3,2} bounce pinned in passing) enters the battery. Pure
    # wiring - the suite file itself is unchanged; its own main()
    # prints seven AC PASS-lines plus the SUITE summary line.
    ("ledger-showcase-statsmonth-straddle3-persist",
     os.path.join(
         "ledger",
         "test_showcase_statsmonth_straddle3persist.py"), 7),
    # R2033 (criteria pre-registered in the backlog R2033 claim row
    # BEFORE this wiring existed - honesty law; AC-FN8): the
    # FUNNEL-LOOP v0.1 four-ring suite (docs/ops/
    # FUNNEL-AUTOMATION-PLAN-v1.md; AC-FN1..FN7 delivered R2032)
    # enters the daily battery. Pure wiring - the suite file itself
    # is unchanged. The suite's own main() prints exactly eight
    # case PASS-lines plus the SUITE summary line (8 criteria).
    ("funnel", os.path.join("funnel", "test_funnel_daily.py"), 8),
    # R2048 tech-queue FIFO head claim (R2047 reseed row): funnel
    # CLI bad-args gate family - the wiring layer absorbs every
    # reject into ONE clean E_FN_BAD_ARGS line + exit 2 (the
    # reconcile_daily family contract), the day is validated before
    # any disk artifact exists, the gate-FAIL exit law and the
    # library raise law stay intact (probe draft one had a
    # substring false positive on datetime.timedelta, fixed with
    # call-paren pinning before delivery; criteria unchanged).
    # (AC-FCG1..FCG7 pre-registered in state/queue/tech.md.)
    ("funnel-cli-gates",
     os.path.join("funnel", "test_funnel_cli_gates.py"), 7),
    # R2049 tech-queue FIFO head claim (R2047 reseed row, second
    # seed): funnel four-ring counter cross-restart persistence -
    # source rows, the stored rollup envelope bytes, same-day replay
    # idempotency, the disk-read previous-day delta (with a
    # fresh-db null control), a double restart cycle, the stored
    # gate/hits column coherence, and hygiene. The delta criterion
    # was amended during delivery: the first draft said "six keys
    # all zero", which is not what a day-over-day delta means -
    # honestly re-registered as each day-scoped key equal to minus
    # the day-one value with the lifetime outstanding delta at zero
    # (the zero-delta face is the AC-FPR5 fresh-db control).
    # (AC-FPR1..AC-FPR8 pre-registered in state/queue/tech.md.)
    ("funnel-persist",
     os.path.join("funnel", "test_funnel_persist.py"), 8),
    # R2050 tech-queue FIFO head claim (R2047 reseed row): funnel
    # inbox cross-day re-scan idempotency + first-write-wins
    # attribution - the three keyed source tables keep the first
    # day's row when the same id reappears on a later day with a
    # different payload, day ring counters book only new ids, the
    # day-window counts stay separate from the lifetime outstanding
    # face, the dispatches full-table re-scan books only new leads,
    # the earlier day's stored envelope stays byte-frozen, and the
    # prev-day delta closes over the previous day. One criterion was
    # amended during delivery: "old-day envelope re-derive is byte
    # identical" is not the product semantics - the lifetime
    # outstanding key follows the whole ledger, so the dual face is
    # registered instead (day-scoped keys frozen, lifetime key live).
    # (AC-FRS1..AC-FRS8 pre-registered in state/queue/tech.md.)
    ("funnel-rescan",
     os.path.join("funnel", "test_funnel_rescan.py"), 8),
    # R2051 tech FIFO head claim (R2047 reseed row): late-arrival
    # re-rollup on an already-booked day - a late inbox row for day D
    # books on the re-run, the day-D counts re-derive and the rollups
    # face still holds exactly one row, a second re-run is
    # byte-identical, the earlier day's stored envelope is frozen
    # while D's delta stays anchored to it, the conservation identity
    # survives a late spend, a late duplicate id is a no-op, the
    # correction propagates into the next day's delta, and the
    # hygiene face is read off the parsed AST.
    # (AC-FRL1..AC-FRL8 pre-registered in state/queue/tech.md.)
    ("funnel-rerollup",
     os.path.join("funnel", "test_funnel_rerollup.py"), 8),
    # R2052 tech-queue FIFO head claim (R2047 reseed row, fourth
    # seed): the funnel conservation identity over a multi-day chain
    # - the lifetime outstanding == granted - spent on every day of a
    # four-day world, the day-window / lifetime separation, key-by-key
    # delta closure, the pre-registered arithmetic chain, an empty
    # day with zero penetration, three-account coherence (stored
    # envelope vs booking-time SQL vs gate), whole-chain replay
    # idempotence (amended during delivery: the lifetime face
    # re-derives on rewrite, so byte identity is asserted on a
    # newest-day replay while day windows stay frozen), and hygiene.
    # (AC-FCV1..AC-FCV8 pre-registered in state/queue/tech.md.)
    ("funnel-conservation",
     os.path.join("funnel", "test_funnel_conservation.py"), 8),
    # R2053 tech-queue FIFO head claim (R2052 reseed row, fifth
    # seed): the per-account token ledger read face - flows grouped
    # by account into granted/spent/outstanding three keys in
    # sorted-account order, the sum of per-account outstanding
    # closing the lifetime rollup total, the day-window vs lifetime
    # vs honest-empty-day law, the blank account as its own bucket,
    # an honest negative overdraft (no clamp), cross-restart
    # byte-identical reads with zero writes, pure-read plus
    # bad-day fail-closed, and hygiene (ASCII, zero network, zero
    # wall clock). (AC-FAR1..AC-FAR8 pre-registered in
    # state/queue/tech.md before the suite existed.)
    ("funnel-account",
     os.path.join("funnel", "test_funnel_account.py"), 8),
    # R2054 tech-queue FIFO head claim (R2052 reseed row): the
    # funnel per-sku order totals read face - the rollup counts
    # orders per day and the ledger face reads flows, but the
    # orders table had no sku-grouped unit/amount aggregation at
    # all. A pure read: one bucket per sku, sorted sku order, the
    # blank sku as its own bucket (never merged into a named one),
    # lifetime vs explicit-day window with an honest empty day,
    # re-booking the same inbox leaves the totals unchanged,
    # bad-day fail-closed with zero row touch, zero writes plus
    # cross-restart byte-identical reads, and hygiene (ASCII, zero
    # network, zero wall clock, deterministic). (AC-FST1..AC-FST8
    # pre-registered in state/queue/tech.md before the suite
    # existed.)
    ("funnel-sku",
     os.path.join("funnel", "test_funnel_sku.py"), 8),
    # R2055 tech-queue FIFO head claim (R2052 reseed row): the
    # funnel dispatch route distribution read face - ring 2 reports
    # the routes of one run only and the rollup counts dispatches
    # per day, so the cross-round dispatches-by-route face did not
    # exist. A pure read: one bucket per route, sorted route order,
    # the honest unrouted archive as its own bucket (never merged
    # into a named route), an unknown route kept instead of dropped,
    # lifetime vs explicit-day window with an honest empty day,
    # idempotent re-dispatch, bad-day fail-closed with zero row
    # touch, zero writes plus cross-restart byte-identical reads,
    # and hygiene (ASCII, zero network, zero wall clock,
    # deterministic). (AC-FRT1..AC-FRT8 pre-registered in
    # state/queue/tech.md before the suite existed.)
    ("funnel-route",
     os.path.join("funnel", "test_funnel_route.py"), 8),
    # R2056 tech-queue FIFO head claim (R2052 reseed row): the funnel
    # daily CLI multi-day evidence determinism - the CLI accepted
    # --evidence (R2033) and the rejected-argument family was pinned
    # (AC-FCG, R2048), but no example covered a D1/D2/D3 chain. This
    # suite drives the real subprocess: one evidence file per day with
    # strict LF/utf-8 and byte equality to the stdout block, day
    # isolation, chain-rerun determinism (day-window keys frozen, the
    # lifetime key recomputing by product design - amended at delivery
    # time), printed envelope equals the stored rollup, the gate/exit
    # contract pair, evidence purity (ASCII, no repo path, no
    # un-injected date), source-table idempotency and hygiene.
    # (AC-FCC1..AC-FCC8 pre-registered in state/queue/tech.md before
    # the suite existed.)
    ("funnel-cli-chain",
     os.path.join("funnel", "test_funnel_cli_chain.py"), 8),
    # R2057 tech-queue FIFO head claim (R2052 reseed row): the funnel
    # inbox classification law - an inbox entry is a regular file with
    # the exact lower-case .json suffix, everything else (other
    # suffixes, directories including one named "fake.json") is junk
    # skipped unopened and never recursed into; a bad in-contract file
    # (bad JSON text, non-object value, empty file, undecodable bytes)
    # rejects the whole ring with FunnArgError before any row is
    # written, and no decoder error escapes the library boundary.
    # (AC-FIN1..AC-FIN8 pre-registered in state/queue/tech.md before
    # the suite or the product change existed.)
    ("funnel-inbox",
     os.path.join("funnel", "test_funnel_inbox.py"), 8),
    # R2058 tech-queue FIFO head claim (R2054 reseed row): the funnel
    # per-sku order totals read face across restarts - the gap AC-FST7
    # left behind (it proves only a single close/reopen of the same
    # face). Three-instance cascade on a three-day order world: the
    # first instance anchors lifetime plus three day windows plus a
    # no-row day; the reopened instance reproduces all five
    # byte-for-byte; a late day-three batch then grows the lifetime
    # face (the blank sku stays its own bucket, the new sku takes its
    # byte-order position) while day one and two stay frozen;
    # re-booking the original inbox is idempotent across the restart;
    # no-row days stay honest empty; the read path is pure and the
    # restart writes nothing; a second restart keeps the injected
    # state stable at a pinned row count; hygiene is AST-checked.
    # (AC-FSP1..AC-FSP8 pre-registered in state/queue/tech.md before
    # the suite existed.)
    ("funnel-sku-persist",
     os.path.join("funnel", "test_funnel_sku_persist.py"), 8),
    # R2059 tech-queue FIFO head claim (R2054 reseed row): the funnel
    # ranked per-sku order totals read face - sku_totals answers "what
    # is in the book?" but nothing ranked the buckets by money, so the
    # amount leaderboard face was missing. sku_top cuts the same buckets
    # by summed amount descending, ties broken by ascending sku byte
    # order, with a dense rank column and a prefix-only cap (no padding,
    # no phantom rows); the blank sku competes as its own bucket, a
    # non-positive or non-integer cap fails closed, day windows match
    # sku_totals, and the read is pure across restarts. (AC-FTP1..AC-FTP8
    # pre-registered in state/queue/tech.md before the suite existed;
    # AC-FTP8 amended in-window from "no clock library" to "no wall
    # clock calls" because datetime is the day-validation import.)
    ("funnel-sku-top",
     os.path.join("funnel", "test_funnel_sku_top.py"), 8),
    # R2060 tech-queue FIFO head claim (R2057 reseed row): the funnel
    # dispatch route distribution read face across restarts - three-day
    # anchor world, byte-identical reopen, post-restart injection with
    # the already-read day windows frozen, idempotent inbox re-drop,
    # honest empty day, pure read (restart writes no rows), a third
    # instance that does not drift again, and the hygiene face.
    # (AC-FRTP1..AC-FRTP8 pre-registered in state/queue/tech.md before
    # the suite existed.)
    ("funnel-route-persist",
     os.path.join("funnel", "test_funnel_route_persist.py"), 8),
    # R2061 tech-queue FIFO head claim (R2058 discovery row): the
    # funnel ring-3 order sku type gate - absent sku stays the blank
    # bucket, JSON scalars take one declared canonical text form,
    # containers reject the whole ring (E_FN_BAD_ARGS, zero rows), the
    # idempotency key law is untouched, and the read faces bucket on
    # the canonical form. (AC-FSK1..AC-FSK8 pre-registered in
    # state/queue/tech.md before the suite existed.)
    ("funnel-sku-gate",
     os.path.join("funnel", "test_funnel_sku_gate.py"), 8),
    # R2062 tech-queue FIFO head claim (R2056 reseed row): the funnel
    # evidence overwrite/rotation law - a brace-free --evidence path
    # keeps the historical single-file overwrite face, the literal
    # {day} token selects one file per day, any other brace form
    # rejects before the wiring layer creates directories, and the
    # write is always zero-append single-dialect. (AC-FCR1..AC-FCR8
    # pre-registered in state/queue/tech.md before the suite existed.)
    ("funnel-evidence-rotate",
     os.path.join("funnel", "test_funnel_evidence_rotate.py"), 8),
    # R2064 tech-queue FIFO head claim (R2056 reseed row): the funnel
    # CLI external-environment independence window - default_paths()
    # is the single module-anchored source for the carrier defaults
    # (so any cwd lands on the same repo-root state/funnel face and
    # produces byte-identical stdout/evidence), an ambient
    # PYTHONIOENCODING=cp936 shell changes no byte of the ASCII face,
    # explicitly passed relative paths stay cwd-relative (the second
    # law), and the gate verdict stays environment-independent.
    # (AC-FCW1..AC-FCW8 pre-registered in state/queue/tech.md before
    # the suite or the product face existed.)
    ("funnel-cli-env",
     os.path.join("funnel", "test_funnel_cli_env.py"), 8),
    # R2069 tech-queue claim (rebuilt R2059 seed window): the sku_top
    # ranking semantics battery - zero-amount buckets keep their rank,
    # negative-amount buckets rank last without clamping or dropping,
    # the cap is a strict prefix of the full board even with three tied
    # amounts (cutting never re-sorts), a late day re-ranks the lifetime
    # face while earlier day windows stay byte-frozen, and the money
    # conservation bound holds. (AC-FTS1..AC-FTS8 pre-registered in
    # state/queue/tech.md before the suite existed.)
    ("funnel-sku-top-rank",
     os.path.join("funnel", "test_funnel_sku_top_rank.py"), 8),
    # R2155 tech-queue FIFO head claim (R2149 reseed row): funnel
    # first-write-wins made auditable - a later submission of an
    # already-booked natural key carrying DIFFERENT money data used to
    # vanish in silence (INSERT OR IGNORE kept the first row). The two
    # money rings now register that divergence once per distinct claim
    # in an append-only table read by book_conflicts(); rings 1/2 keep
    # first-write-wins without registration (lead-text divergence is a
    # UGC content-safety matter, not a bookkeeping ruling). Ring return
    # dictionaries and every read face are unchanged (pure addition).
    # (AC-FSW1..AC-FSW8 pre-registered in state/queue/tech.md before
    # the suite or the product face existed.)
    ("funnel-firstwrite",
     os.path.join("funnel", "test_funnel_firstwrite.py"), 8),
    # R2039 explore-queue FIFO head claim (R2011 reseed row):
    # proposal register/sign write-side gate family
    # cross-restart same-code example - the 17-probe battery
    # (11 register-side: dup id, seven bad-args forms, the
    # args-before-content-gate order probe, the content-gate
    # hit; 6 sign/read-side: unknown proposal, outside-window,
    # window-before-dup order probe, duplicate sign, self
    # sign, unknown read) rejects with an identical ordered
    # code vector on instances one/two/three across two
    # full-stack restarts on a POPULATED registry world, zero
    # side effects per probe batch, post-restart liveness with
    # the world-growth battery invariance, zero-token law,
    # hygiene (suite-only).
    # (AC-PPG1..AC-PPG7 pre-registered in
    # state/queue/explore.md).
    ("ledger-proposal-gatepersist",
     os.path.join("ledger",
                   "test_proposal_gatepersist.py"), 7),
    # R2040 explore-queue FIFO head claim (R2039 reseed row):
    # proposal gate family ZERO-REGISTRATION boundary world
    # cross-restart same-code example - the boundary-state gap
    # fill beside the R2039 populated-world face: the identical
    # ordered R2011 AC-PBZB2 8-probe battery (sign-side unknown
    # proposal, six register bad-args, content-gate hit)
    # rejects with an identical ordered code vector on
    # instances one/two/three across two full-stack restarts
    # on a zero-registration boundary world, zero side
    # effects per probe batch, honest empty envelopes
    # byte-identical around every batch and across all
    # instances, zero-token law with zero phantom memorial
    # awards, hygiene (suite-only).
    # (AC-PBZG1..AC-PBZG7 pre-registered in
    # state/queue/explore.md).
    ("ledger-proposal-gateboundary-persist",
     os.path.join("ledger",
                   "test_proposal_gateboundarypersist.py"), 7),
    # R2041 explore-queue FIFO head claim (R2040 reseed row):
    # proposal sign-side bad-args gate family cross-restart
    # same-code example - the three-shape gap fill beside the
    # R2039/R2040 batteries (neither carried the sign-side
    # account/id/tick argument gates): an ordered 12-probe
    # battery (1 well-formed control reaching the unknown
    # branch, 11 bad-args probes: 4 account shape, 2 proposal
    # id shape, 5 tick shape) rejects with the identical pinned
    # code vector on instances one/two/three across two
    # full-stack restarts on a zero-registration boundary
    # world; the control probe versus the bad-args probes is
    # the mechanical proof of the bad-args-before-unknown
    # ordering law, zero side effects per probe batch, honest
    # empty envelopes byte-identical around every batch,
    # zero-token law with zero phantom memorial awards,
    # hygiene (suite-only).
    # (AC-PSG1..AC-PSG7 pre-registered in
    # state/queue/explore.md).
    ("ledger-proposal-signbadargs-persist",
     os.path.join("ledger",
                   "test_proposal_signbadargspersist.py"), 7),
    # R2068 explore-queue FIFO head claim (R2041 reseed successor):
    # proposal sign-side bad-args gate family LOADED-WORLD
    # cross-restart same-code example - R2041 pinned the three
    # shape gates on a zero-registration boundary world, this
    # window pins them on a loaded world (two proposals, three
    # signs) where the shape gates have live business gates
    # behind them: an ordered 15-probe battery (1 control on a
    # ghost id, 11 shape probes on the KNOWN id, 3 orthogonal
    # business-gate probes) rejects with the identical pinned
    # vector on instances one/two/three across two full-stack
    # restarts, proving both the bad-args-before-{window,self,
    # dup} ordering law and that the three business gates stay
    # reachable; loaded read faces byte-identical around every
    # batch and across restarts, qualified state never flips,
    # zero-token with zero phantom memorial, hygiene
    # (suite-only).
    # (AC-PSL1..AC-PSL7 pre-registered in
    # state/queue/explore.md).
    ("ledger-proposal-signbadargs-loadedpersist",
     os.path.join("ledger",
                   "test_proposal_signbadargspersist_loaded.py"), 7),
    # R2070 explore-queue FIFO head claim (R2042 seed row): the lobby
    # chat mute / idempotency boundary family - the idem gate sits
    # after the content gates and before the rate/mute gate, so an
    # in-TTL (client_msg_id, text) replay still answers
    # chat.duplicate inside a mute window (no budget, no violation,
    # no store row) while an expired replay falls through into the
    # mute refusal; the idem cache is lobby-scoped, so a second
    # connection can seed a key a muted connection replays to a
    # duplicate; mute accounting belongs to the rate gate alone (the
    # five orthogonal refusals keep the counters at zero); a
    # deterministic fake clock replaces server.time so windows move
    # without sleeps, and the shipped config is only TTL-compressed
    # in memory. (AC-CMI1..AC-CMI8 pre-registered in
    # state/queue/explore.md before the suite existed.)
    ("lobby-chat-mute-idem",
     os.path.join("lobby", "test_chatmute_idem.py"), 8),
    # R2072 evidence single-writer helper: one LF/utf-8 writer for
    # evidence logs (normalise before write, atomic replace, post-write
    # dialect assertion) plus a read-only census wiring check - the
    # recurring CRLF/LF mixture that failed reconcile-daily-census cd7
    # in R2068/R2069/R2070 gets a mechanical birth-place guard.
    # (AC-EVD1..AC-EVD8 pre-registered in state/queue/tech.md R2072.)
    ("os-evidence-writer",
     os.path.join("..", "os", "test_evidence_writer.py"), 8),
    # R2172 directory batch face for the same writer: census a whole
    # directory, repair only the flagged .log files, report before and
    # after bytes/lines, and roll the batch back on any failure.
    # (AC-EVDB1..AC-EVDB8 pre-registered in state/queue/tech.md R2172.)
    ("os-evidence-writer-dir",
     os.path.join("..", "os", "test_evidence_writer_dir.py"), 8),
    # R2990: the crawl record reader/writer behind the scanner's [QA] crawl
    # limb (qa/crawl-log.jsonl, three fields: source_url / fetched_at /
    # verdict). The limb used to judge a crawl by a smoke file's mtime, which
    # measured one day's PASS from a gallery screenshot plus a suite payload.
    # (AC-CR1..AC-CR4 pre-registered in src/os/backlog.md R2990 PIN row.)
    ("os-crawl-record",
     os.path.join("..", "os", "test_crawl_record.py"), 4),
    # R2991: the executor the record face never had. R2990 shipped a writer and
    # a reader, and nothing but that writer's own suite ever called it, so the
    # daily-crawl limb stayed an honest red no round could fill. This suite
    # grades the two ways a crawl executor lies: a judgement that cannot tell a
    # changed page from an unchanged one, and a failed retrieval that lands a
    # record anyway. (AC-RUN1..AC-RUN4 pre-registered in src/os/backlog.md R2991.)
    # R2992 adds the two faces a repeating beat needs: a failure side channel no
    # judgement face reads, and a day gate that makes the beat idempotent.
    # (AC-RUN5..AC-RUN6 pre-registered in src/os/backlog.md R2992 PIN row.)
    # R2993 gives that side channel its first READER (summarize_failures plus the
    # --failures CLI) and the launcher block its first offline arm.
    # (AC-RUN7..AC-RUN8 pre-registered in the R2993 PIN row.)
    # R2994 persists ONE failure-count row per day (rewritten in place, so a
    # ten-minute beat cannot append duplicates), gives it a reader, and pins the
    # launcher's --root $Project anchor. Display face only: the scanner never
    # reads it. (AC-RUN9..AC-RUN10 pre-registered in the R2994 PIN row.)
    # R2996 adds the trend's EVIDENCE label (side / history / none) and the
    # failure CLASS bucket, so a pruned side channel cannot read like a source
    # that never failed. (AC-RUN13 pre-registered in the R2996 PIN row.)
    # R2997 adds the recurrence WEIGHT (recur=<sources>:<failures>, none when
    # the side channel is gone) and the single failure_kind() bucket shared by
    # --failures and the trend line. (AC-RUN14 pre-registered in the R2997 PIN.)
    # R2999 adds the SIZE face --failures gained (bytes / physical lines /
    # display-only size_gate against the group water line) and corrects the
    # 20MB denominator that this checkout's hook never had. (AC-RUN16 pinned in
    # the R2999 PIN row before the code.)
    # R3000 puts the same size face on the HISTORY line (bytes only - `lines`
    # was measured to restate days after a beat rewrite) and pins the
    # above-reference path as a pure function. (AC-RUN17 pinned in the R3000
    # PIN row before the code.)
    # R3002 adds the STABILITY face: flips= counts success -> failure
    # transitions for the newest source, so a stable repair and a source fixed,
    # broken and fixed again stop reading the same row. (AC-RUN19 pinned in the
    # R3002 PIN row before the code.)
    # R3005 adds the WINDOW BREADTH face: pending=<no>/<judged> answers for
    # every source in the window, not only the newest one, while unmeasured
    # sources stay outside both numbers. (AC-RUN22 pinned in the R3005 PIN row
    # before the code.) R3006 names one pending source beside the count; an
    # unjudged= field was refused on measurement as pure arithmetic.
    # (AC-RUN23 pinned in the R3006 PIN row before the code.)
    # R3007: pending_age_d= answers how long the NAMED source has been gone;
    # AC-RUN24 pinned in the R3007 PIN row before the code.
    # R3008: pending_age_min_d= answers how long the NEWEST pending source has
    # been gone (the other end of the age span); pending_age_max_d was measured
    # and refused as a restatement of pending_age_d. AC-RUN25 pinned in the
    # R3008 PIN row before the code.
    # R3010: pending_old=<n>/<judged> answers whether a source that fell OUT of
    # the window is still gone; rewriting pending= to include it was measured
    # and refused (its denominator is the sources= the same line names).
    # AC-RUN27 pinned in the R3010 PIN row before the code.
    # AC-RUN28 (side-channel reach) pinned in the R3011 PIN row before the code.
    # AC-RUN30 (youngest old waiter) pinned in the R3013 PIN row before the code.
    # AC-RUN31 (per-source old-waiter list on its own read-only face) pinned in
    # the R3014 PIN row before the code; the row keeps its shape.
    # AC-RUN32 (why an empty old table is empty, and how far it reaches) and
    # AC-RUN33 (when the channel was last written) pinned in the R3015/R3016
    # PIN rows before the code; AC-RUN35 (which lines are unusable) pinned in
    # the R3018 PIN row before the reader existed; AC-RUN36 (the same blind
    # spot on the daily history) pinned in the R3019 PIN row.
    # R3020 added AC-RUN37: the rewrite's own eaten lines leave a durable
    # dropped= on the day row (36 -> 37, the same row).
    # R3021 added AC-RUN38: that number now has a header face, and a row
    # written before the field reads none rather than an invented zero
    # (37 -> 38, the same row).
    # R3022 added AC-RUN39: the step that writes the eaten-lines count now
    # says it on its own header, appended so the older tokens keep position
    # (38 -> 39, the same row).
    # R3023 added AC-RUN40: every day row's own eaten count now has a listing
    # of its own - file order, none for a row written before the field, no sum
    # - because the DAYS header prints one line (39 -> 40, the same row).
    # R3024 added AC-RUN41: that listing takes an OPT-IN day window measured
    # back from the file's own newest row, and a truncated list names itself on
    # the header instead of printing fewer rows (40 -> 41, the same row).
    # R3025 added AC-RUN42: --days is a ROW limit on this face while the same
    # number is a DAY window elsewhere, so the line now prints series_limit=,
    # series_shown=, series_outside= and window_rows= (41 -> 42, the same row).
    # R3026 added AC-RUN43: the pairs themselves can be asked for by day window
    # through --series-days, with the row limit still capping how many print
    # (42 -> 43, the same row).
    # R3027 added AC-RUN44: a calendar day with no row is named by
    # --series-absent instead of reading like a measured zero (43 -> 44, the
    # same row). R3028 added AC-RUN45: days_present beside the gap count, so
    # present + gap = series_window (44 -> 45, the same row).
    # R3029 adds AC-RUN46: present + repeat = window_rows (45 -> 46).
    # R3030 adds AC-RUN47: a same-day repeat names whether its on_day grew,
    # so retry_rows <= repeat_rows (46 -> 47, the same row).
    # R3031 adds AC-RUN48: the window is day-keyed, so no width can split a
    # day, repeat/retry are exact, and window_from names the cut (47 -> 48).
    # R3032 adds AC-RUN49: the silent-day list stops at one month while
    # series_absent keeps the full total (48 -> 49, the same row).
    # R3033 adds AC-RUN50: --series-absent-limit names more of that list on
    # request, opt-in, with the default still one month (49 -> 50).
    # R3034 adds AC-RUN51: the line now quotes its own byte length under the
    # full list (absent_all_bytes), so the ask has a price before it is made
    # (50 -> 51).
    # R3035 adds AC-RUN52: the windowed per-day header now quotes what the
    # whole block would cost (rows_all_bytes), so dropping the window has a
    # price on the line that truncates (51 -> 52).
    # R3036 adds AC-RUN53: the windowed header now also quotes the total bytes
    # the whole run prints (output_bytes), so choosing a window has a price on
    # the line that describes it (52 -> 53).
    # R3037 adds AC-RUN54: the header now also quotes the block THIS run prints
    # (shown_bytes), so both halves of that total are readable even when the
    # window truncates (53 -> 54).
    # R3038 adds AC-RUN55: the header now also prices its own width
    # (header_bytes), so the total splits with no unwritten newline constant
    # (54 -> 55 -> 56 -> 57).
    # R3040 adds AC-RUN57: the pairs segment prices itself (series_bytes).
    # R3041 adds AC-RUN58: that segment also names which source ate the width
    # (series_day_bytes / series_on_bytes), 57 -> 58.
    # R3042 adds AC-RUN59: the pairs a --days cap drops have a price
    # (series_all_bytes against series_bytes), 58 -> 59; R3043 adds
    # series_dropped_from so the cap names the day it cut back to, 59 -> 60;
    # R3044 adds series_dropped_shared and cuts in day order, 60 -> 61.
    # R3046 names the default face's window anchor, 62 -> 63.
    # R3047 makes the faces' clock an input (--at) so the suite cannot rot
    # at midnight, 63 -> 64.
    # R3048 makes the day of a stamp the day of the INSTANT, 64 -> 65.
    # R3049 makes both failure read faces print the day they window by
    # (`day=`), 65 -> 66, and R3050 (a day whose only row is malformed is now
    # named on both faces as `bad_days=`), 66 -> 67.
    # R3051 gives the SIDE channel the same word on all three faces that print
    # bad=, 67 -> 68. R3052 makes each BAD-LINE row carry its own day on both
    # faces, 68 -> 69; R3053 gave the bad-line reason the repair word, 69 -> 70;
    # R3054 makes the day law a whole-value test (a stamp that only starts with
    # a day is no day), 70 -> 71. R3055 makes every count and span take the day
    # of the INSTANT (the window head's own law), 71 -> 72; R3056 makes every
    # ORDERING site compare the instant rather than the text, 72 -> 73; R3057
    # echoes one fact at one precision on every face, 73 -> 74; R3058 names the
    # LAST-written row when two rows share the newest instant and publishes how
    # many share it, 74 -> 75. R3059 adds the trend's source count beside that
    # name (newest_srcs=, AC-RUN76), 75 -> 76. R3060 names the OTHER source at
    # that instant (newest_twin=, AC-RUN77), 76 -> 77. R3061 judges that other
    # source's own health on the same R3004 law (twin_ok=, AC-RUN78), 77 -> 78.
    # R3062 names the source whose error the channel face prints, so the two
    # faces cannot disagree on one fact (newest_src=, AC-RUN79), 78 -> 79;
    # R3063 counts the distinct error texts at the newest instant
    # (newest_errors=, AC-RUN80), 79 -> 80; R3064 counts the distinct failure
    # classes there (newest_kinds=, AC-RUN81), 80 -> 81.
    ("os-crawl-runner",
     os.path.join("..", "os", "test_crawl_runner.py"), 83),
    # R2126 birth-place cleanup for the sandbox worlds themselves: the
    # battery reclaims only what it just created, behind the same name /
    # signature anchors and the same rename probe the standalone sweep
    # uses (D-20261025-15 TEMP governance, owner-side fix).
    # (AC-TMP1..AC-TMP8 pre-registered in state/queue/tech.md R2126.)
    ("ledger-tmp-sweep",
     os.path.join("..", "os", "test_tmp_sweep.py"), 18),
    # R2151: the writer-census drift detector itself gets negative
    # coverage (three shell-capture dialects must be caught by name)
    # and a per-file disposition face so a rebuilt file can return to
    # DRIFT-CLEAN without a whole-baseline re-freeze.
    # (AC-CDN1..AC-CDN8 pre-registered in state/queue/tech.md R2151.)
    ("ledger-census-negative",
     os.path.join("..", "os", "test_census_negative.py"), 13),
    # R2712: the disposition face above was one-directional, so a
    # genuine one-off evidence file in a non-tee dialect flagged
    # new-dialect forever and the only exit was a whole-baseline
    # re-freeze that also masks unrelated drift. --baseline-add adds
    # EXACTLY ONE named file and reports any remaining drift instead of
    # claiming a green it does not have.
    # (AC-WCB7-1..AC-WCB7-6 pinned in the suite header BEFORE the face.)
    ("ledger-census-baseline-add",
     os.path.join("..", "os", "test_census_baseline_add.py"), 6),
    # R2152: the round ledger line that the F3 law and the
    # status-export self_drive face derive from gets a machine check -
    # pinned parse, bad-shape family with its gate order, the
    # narrative/ledger coverage law, the tail window and a live gate
    # over state.json.
    # (AC-LGR1..AC-LGR8 pre-registered in state/queue/tech.md R2152.)
    ("os-ledger-lines",
     os.path.join("..", "os", "test_ledger_lines.py"), 8),
    # R2224: the coverage law learns the audit scope. R2223 measured that
    # the 78500B waterline and the ">=30 ledger and >=30 round lines in
    # the LIVE log" law are mutually unsatisfiable at current line sizes,
    # so the counts now come from the live window plus the folded archive
    # sections while the actionable drift set stays LIVE-only.
    # (AC-LGA1..AC-LGA9 pre-registered in state/queue/tech.md R2224; AC-LGA9
    # added at R2914 - the scoped fold-carry law; AC-LGA10 added at R3084 -
    # presence reads through LEDGER_PRESENCE_RE while the shape law keeps
    # refusing a dated prefix at birth; AC-LGA11 added at R3086 - the
    # archive COUNT face reads the same presence law and the fold-carry
    # report names split rounds and same-window gaps without gating on
    # either. AC-LGA13 added at R3089: every published position also
    # carries the archive's own file, in-file ordinal and marker line.
    # AC-LGA14 added at R3092: the CLI appends prov=tracked=<n>/<total>
    # (or prov=n/a when the index cannot be read) to the printed line, so
    # the reader learns how strong the loc claim is; a library report
    # without provenance keeps the pre-R3092 bytes.)
    # R3356: AC-LGA15 added - a named fold-carry exemption whose two halves
    # (no ledger line anywhere / the round's own narrative carries the
    # recorded span) are re-proved on every read, so 14 -> 15.
    # R3497: AC-LGA16 added - the three evidence kinds now carry their own
    # refusal arms (a receipt that names the budget part, an entry narrower
    # than the archive summary, a receipt or payload on a round the table
    # does not name, an entry with no evidence kind), so 15 -> 16.
    # R3499: the preview page-pair census - an mtime gap is published as a
    # bucket, a split is claimed only when the two halves' last commits
    # differ, and a freeze register excuses one only while BOTH halves still
    # match their registered sha256 (AC-PPC1..AC-PPC7 were pinned in
    # src/os/backlog.md before tools/preview_pair_census.py existed).
    # R3508: one landed face prints a byte count for every preview half, this
    # page's own two included, so its digest can never be a stable measurement
    # and the census and the entry index took turns reddening each other; that
    # pair is recorded as a READING (class plus last commit), the exclusion is
    # detected from the landed html rather than trusted from a list, and both
    # negative controls are pinned by AC-PPC8, so 7 -> 8.
    # R3522: the census row had recorded 8 criteria while the shipped suite
    # already carried 9 arms, so the registry and the suite disagreed before
    # this round touched anything. Corrected to the measured arm count and
    # extended by AC-PPA1..AC-PPA5, which pin the replay-receipt admissibility
    # face (contract, an independent digest recount, the three negative
    # controls by their exact reasons, the landed pair plus its tamper/label
    # controls, and the staleness gate that names a row whose live bytes moved).
    # R3687: same staleness class as face-pair-receipt below - the suite records
    # one AC-PPC/AC-PPA arm per criterion and prints 16/16, and a recount of the
    # names it grades reads 16 (AC-PPA1..5, AC-PPC1..9, AC-PPC13, AC-PPC14), so
    # 14 understated the row by the two AC-PPC13/14 pins.
    ("preview-pair-census",
     os.path.join("..", "os", "test_preview_pair_census.py"), 16),
    # R3500: the per-face receipt answers the census's open question one face
    # at a time - the producer renders into a scratch directory, the shipped
    # post-render channel is applied, and the result is compared with the
    # landed html byte for byte. A pair is excused only when that comparison
    # is exact; a page older than the renderer is explained and still counted
    # as a split (AC-PPR1..AC-PPR6 pinned in src/os/backlog.md before
    # tools/face_pair_receipt.py existed; AC-PPR7 pinned at R3501 before the
    # second face was registered, so a producer that cannot render into a
    # scratch directory is refused at registration time).
    # AC-PPR8 pinned at R3504 before the fifth face was registered: a producer
    # that applies the channel itself is compared directly, with no block
    # surgery to hide a gap).
    # AC-PPR9 pinned at R3505 before the sixth face was registered: a live
    # shoot can never re-render to bytes, so its page half is replayed from the
    # landed report, position independence is required of the renderer, and the
    # only tolerated difference is the channel's own shelf stamp - proved
    # narrow by a negative control).
    # AC-PPR10 pinned at R3506 before the seventh face was registered: a
    # live-RUN producer (an ephemeral loopback port and a clock stamp on the
    # page) is replayed from the report it shipped beside, and the claim is
    # two half-claims - the page equals the producer's render plus the shipped
    # channel block up to its shelf stamp, and the report half reproduces the
    # landed json byte for byte once the working tree's newline is adopted;
    # one changed fact in the report still reads drift.
    # AC-PPR11 pinned at R3507 before the eighth face was registered: a
    # whole-document producer that prints its own byte sizes into BOTH halves is
    # replayed from the report it shipped beside, with the sizes stamp read back
    # OFF THE LANDED PAGE - the page keeps the pre-channel numbers (LF) while the
    # report keeps the post-channel ones (working tree CRLF), so neither can
    # stand in for the other; the report half must reproduce byte for byte after
    # the newline is adopted and the channel's size patch runs, and one changed
    # carrier fact still reads drift.
    # R3509: AC-PPR12 grades a facts-report face whose page carries NO loopback
    # port stamp - a producer that measures its world in process (membership
    # benefit) may only use the stamps its own landed report records, every
    # declared key must be present or the replay refuses, and a face that
    # declares port=true still refuses a page without its port.
    # R3510: AC-PPR13 grades a wall-clock producer whose tx ids are content
    # hashes over the write second (ledger business) - the replay pins the
    # ledger clock to the second the landed report records, re-seeds through the
    # producer's own seed_demo and runs reconcile in process; one second later
    # the three landed tx ids must NOT reproduce, so the pin is load-bearing.
    # R3687: the row's criteria count sat five pins behind its own suite. The
    # suite records one AC-PPR arm per criterion and prints 18/18, and an
    # independent recount of the names it grades reads 18 (AC-PPR1..AC-PPR18),
    # so 13 understated the row and every graded leg read
    # "red-unit undeclared=face-pair-receipt:18!=13". Corrected to the measured
    # pin count rather than widening the undeclared-unit law (AC-BSGB14).
    ("face-pair-receipt",
     os.path.join("..", "os", "test_face_pair_receipt.py"), 18),
    ("os-ledger-archive",
     os.path.join("..", "os", "test_ledger_archive.py"), 16),
    # R3091: the archive's own provenance is now readable WITHOUT a child
    # process - the tracked set comes from the repository index (DIRC v2
    # only; 3/4 and a bad magic are refused by name), so a reader of a
    # published FOLD-CARRY locator can say which of the three archives git
    # actually backs (measured live: 11 tracked, 09/10 not, 656872B /
    # 6666 entries, agreeing with 'git ls-files logs' on all rows).
    # (AC-APR1..AC-APR6 pinned in src/os/backlog.md R3091 BEFORE the file.)
    ("os-archive-provenance",
     os.path.join("..", "os", "test_archive_provenance.py"), 6),
    # R2157: the baseline is the gate's only exemption channel, so its
    # semantics are pinned - one entry exempts one round only, a stale
    # entry is reported instead of rotting quietly, a broken baseline
    # fails closed under its own code with zero writes, and an absent
    # baseline equals --no-baseline.
    # (AC-LGB1..AC-LGB8 pre-registered in state/queue/tech.md R2157.)
    ("os-ledger-baseline",
     os.path.join("..", "os", "test_ledger_baseline.py"), 8),
    # R2580: the kind table says a fold line is "other", but the fold
    # summary a fold leaves behind begins with the round it folded, so
    # NARRATIVE_RE read it as a round narrative - and once a fold archived
    # that round's ledger line while keeping the summary live, the live
    # audit reported a round with no ledger at all (the red this window
    # battery carried). This suite pins the word-bounded guard, the
    # unchanged shipped families, and the real-tree live face.
    # (AC-FCLS1..AC-FCLS6 pre-registered in state/queue/tech.md R2580.)
    ("os-ledger-fold-kind",
     os.path.join("..", "os", "test_ledger_fold_kind.py"), 6),
    # R2581: that guard was still anchored at the line start and knew only
    # the bare "fold" inflection, so a date-stamped summary and the
    # past-tense "folded" form fell back to the narrative pattern and
    # re-opened the same gap. This suite pins both shapes as other, pins
    # that nothing is over-swallowed, and pins the real-tree live face
    # beside the R2580 suite still reading 6/6.
    # (AC-LKND1..AC-LKND6 pre-registered in state/queue/tech.md:626.)
    ("os-ledger-fold-kind-dateprefix",
     os.path.join("..", "os", "test_ledger_fold_kind_dateprefix.py"), 6),
    # R2815: the same guard, one inflection further - a capitalized fold
    # summary and the third-person "folds" form both fell back to the
    # narrative pattern and reported a false missing-ledger gap, measured
    # at HEAD over five fixture lines. (AC-LKNF1..AC-LKNF6 pre-registered
    # in state/queue/tech.md:715.)
    ("os-ledger-fold-kind-inflection",
     os.path.join("..", "os", "test_ledger_fold_kind_inflection.py"), 6),
    # R2153: the double-run identity dialect gets one dialect instead of
    # two - explicit bytes/conclusions modes, claim verification against
    # the files (a byte claim that does not hold is a false claim) and a
    # read-only audit of the whole qa/ evidence directory with a shipped
    # known-defect baseline.
    # (AC-RID1..AC-RID8 pre-registered in state/queue/tech.md R2153.)
    ("os-run-identity",
     os.path.join("..", "os", "test_run_identity.py"), 8),
    # R2238: a correction rerun of an evidence stem gets its own -retry
    # suffix instead of sharing -run2 with the double-run identity pair,
    # so the identity auditor never reads a rerun body as a file-pair
    # claim and the known-defect baseline stops growing for that class.
    # (AC-RTN1..AC-RTN6 pre-registered in state/queue/tech.md R2238.)
    ("os-retry-naming",
     os.path.join("..", "os", "test_os_retry_naming.py"), 9),
    # R2154: the round's closing station - the ledger line this window
    # just wrote is checked where it is written (parseable, settleable
    # reason, newer than everything already settled) instead of being
    # discovered by a later window, with one LEDGER OK <round> echo.
    # (AC-LGN1..AC-LGN8 pre-registered in state/queue/tech.md R2154.)
    ("os-ledger-closeout",
     os.path.join("..", "os", "test_ledger_closeout.py"), 8),
    # R2156: the logs/ inventory learns to read the qa/ evidence tree -
    # default byte identity, growth adaptivity, inode de-duplication across
    # overlapping roots and hard links, fail-closed root gates and retention
    # protection, so a "whole disk" census can no longer be green while
    # blind to the proof files the rounds produce.
    # (AC-LTI1..AC-LTI8 pre-registered in state/queue/tech.md R2156.)
    ("os-logs-inventory",
     os.path.join("..", "os", "test_logs_inventory.py"), 31),
    # R2244: the standing-line floors (main >= 5, tech >= 10, explore >= 10)
    # become a reading instead of a mid-window discovery - a read-only gauge
    # over the three queue files, column-0 row law, gate markers reported but
    # never claimable, honest zero for an empty queue and fail-closed for a
    # missing one.
    # (AC-QF1..AC-QF8 pre-registered in state/queue/tech.md R2240 a.)
    ("os-queue-floor",
     os.path.join("..", "os", "test_queue_floor.py"), 8),
    # R2245: the state.json log fold becomes one callable instead of a
    # hand-run surgical habit - a waterline verdict read from the disk size,
    # a fold predicate with verbatim window bytes and token coverage, a
    # byte-verified archive append that never rewrites, a read-only --check
    # and an execute path that lands exactly on its own prediction or
    # refuses before any write.
    # (AC-SF1..AC-SF6 pre-registered in state/queue/tech.md R2240 b.)
    # R3088: AC-SF7 - the fold vehicle reads the target archive's markers
    # before it writes and refuses a silent reuse of one (measured: 4 markers
    # shared by 5 post-pin windows, 2 of them the R3085 repair folds).
    ("os-state-fold",
     os.path.join("..", "os", "test_state_fold.py"), 8),
    # R3369: the BOARD carrier fold (AC-BLF1..AC-BLF6 pinned in
    # src/os/backlog.md before tools/backlog_fold.py existed) - the board every
    # window opens had grown to 5,049,109 B over 761 round blocks, so the
    # carrier rather than the work limited each read. The fold keeps the newest
    # round labels live, moves the rest verbatim into a byte-verified archive
    # append, and refuses before any write.
    ("os-backlog-fold",
     os.path.join("..", "os", "test_backlog_fold.py"), 6),
    # R3371: the replacement ledger has never had one writer - the shard runner
    # publishes a RUNNING partial in place while a leg runs, so a same-window
    # re-run replaces its own transient and five rows read as chain breaks. The
    # partial now declares itself, the row records what it replaced, and the
    # diagnosis classifies each break on shipped facts only.
    ("os-qa-chain",
     os.path.join("..", "os", "test_qa_chain.py"), 11),
    # R2567: the fold FACE state_fold.py never shipped (AC-SFOLD1..AC-SFOLD6
    # pinned at R2548): shipped predicate reused, archive copy proved byte-equal,
    # ledger coverage read THROUGH the archive, layout writer/reader agreement,
    # and a gate that only clears at or under the waterline.
    # R3189: the rc=3 family (StateFoldError) publishes error/stage/detail/
    # after_write under --json, and a backup path that cannot be written is a
    # named refusal instead of an uncaught traceback.
    # R3192: a failed state write takes the appended archive block back and
    # removes the backup, so the refusal reads stage='rolled-back' with
    # after_write=False instead of leaving a half-landed fold behind.
    ("os-state-fold-run",
     os.path.join("..", "os", "test_state_fold_run.py"), 18),
    # R2407: a tokens line is not automatically a block's LAST line - a round
    # may append disclosures after its ledger, and the R2405 fold then left
    # R2395's ledger in the archive while the rest of the round stayed live.
    # The fold now refuses a window whose last moved line is round X's tokens
    # line while the first kept line still opens with that same round.
    # (AC-FRB1..AC-FRB6 were registered at R2407 AFTER the repair - the suite
    # docstring records that ordering; the debt row fold-block-boundary has
    # carried the item intent since R2336.)
    ("os-fold-round-block-boundary",
     os.path.join("..", "os", "test_fold_round_block_boundary.py"), 6),
    # R2246: the state.json write canon as one callable - the bare-LF and
    # off-indent drift repaired by hand twice (R2243, R2245) now has a
    # measured layout report, a payload-preserving canonical rewrite and an
    # atomic write that refuses any payload change.
    # (AC-SIO1..AC-SIO9 pre-registered in state/queue/tech.md as the R2246
    # claim; AC-SIO9 added at R3179 for carrier-gate parity; AC-SIO10 added at
    # R3180 so every write site publishes the fold door own reading; AC-SIO11
    # added at R3181 so a refused write lands nothing and every entry shape
    # the writer emits is a shape its own reader counts; AC-SIO12 added at
    # R3182 so eight spaces stay disease on both faces and the gate composite
    # is published under its own name instead of the EOL face.)
    ("os-state-io",
     os.path.join("..", "os", "test_state_io.py"), 12),
    # R2833: the one vehicle that appends to state.json. It reads through
    # state_io and gates through ledger_lines BEFORE writing, so a round
    # line that forgot its date prefix is refused at the write site rather
    # than discovered later by a crash or a battery leg (AC-RSA1..AC-RSA10).
    ("os-state-append",
     os.path.join("..", "os", "test_state_append.py"), 13),
    # R2838: retiring a one-off family does not stop it from growing again -
    # 226 state_append_R*.py and 682 export_R*/closeout_R*.py were deleted and
    # nothing refused the next one (R2837 disclosure (b)). The law is a freeze
    # round, not a 904-name allowlist: any _R<digits>[a-z]?.py at or above the
    # freeze round is refused, so the reading only ever gets stricter and never
    # needs an entry (AC-OOS1..AC-OOS6).
    ("os-one-off-round-scripts",
     os.path.join("..", "os", "test_one_off_round_scripts.py"), 6),
    # R2840 AC-HK7: the commit-side call site of the same freeze law.
    # R2926: +5 AC-EVB criteria (evidence dialect refused at the commit).
    # R2933: +5 AC-CGH criteria (the same census asked over the WORKING TREE,
    # so an unstaged or index-disk-divergent shell capture is refused too).
    ("os-pre-commit-gate",
     os.path.join("..", "os", "test_pre_commit_gate.py"), 22),
    # R2835: closing a round used to be two commands in two processes, so a
    # face (derived FROM state) could be published while the state write
    # failed - the R2831 defect with a different trigger. closeout.py makes
    # the state step a hard, re-read precondition for the face step and owns
    # no write path of its own (AC-COUT1..AC-COUT7). R2839 adds the one-off
    # gate call site (AC-OOSW1..AC-OOSW7).
    # R3095: the vehicle now asks the closeout gate tree faces before it
    # publishes the CEO face, and a world that builds no tree says so on
    # its own line instead of being silently unasked.
    # R3105: the vehicle prints the gate's own fine print, so a refusal that
    # read "census=FAIL" now also names the cause (AC-COUT9, six arms).
    # R3106: the not-asked line spells all three gate inputs (qa/baseline/doc)
    # and derives missing= from them - measured, one sentence covered three
    # different defects and called a world with qa+doc treeless (AC-COUT10).
    # R3108: it also carries a derived hint - a file named qa no longer prints
    # what an absent qa prints, and a near-name baseline is named with its real
    # count (AC-COUT11). R3109: AC-COUT12 asks whether the round output names
    # the baseline its census face judged (23 -> 24). R3111: AC-COUT13 asks
    # whether the closed round also aligns the heartbeat row through its one
    # birth site (24 -> 25). R3120: the stage sweep line the vehicle prints has
    # zero readers and no arm, so AC-COUT15 pins its two shapes (26 -> 27).
    # R3124: AC-COUT17 prints the tree-gate ledger on BOTH paths and the
    # corpus beside the milliseconds (measured: 69.9% of the `flags` face is
    # the whole-blob read, not the file count), so this suite is 29.
    ("os-closeout",
     os.path.join("..", "os", "test_closeout.py"), 29),
    # R2248: carried debt becomes a readable register instead of log prose -
    # column-0 rows with known keys only, unknown and duplicate keys
    # refused, at most one first item, a three-window staleness alarm with
    # its own exit code, honest empty and honest absent readings.
    # (AC-DEBT1..AC-DEBT6 pre-registered in state/queue/tech.md R2240 c;
    # AC-DEBT7 and AC-DEBT8 landed in the same window as the code.)
    ("os-debt-register",
     os.path.join("..", "os", "test_debt_register.py"), 8),
    # R2250: the CEO-visible face gets its time axis judged - the export's
    # age against the 24h freshness gate and the announced milestone
    # against the 48h window, with a missing due stamp reported as an
    # honest unknown instead of a fabricated pass. Shape and derivation
    # stay with check_export_consistency, so this is not a second wheel.
    # (AC-EXP1..AC-EXP6 pre-registered in state/queue/tech.md as the
    # R2240 d seed BEFORE the code existed.)
    ("os-export-freshness",
     os.path.join("..", "os", "test_export_freshness.py"), 6),
    # R2251: the debt register gets a writer that uses the reader's own law -
    # a row appended at the end of the Open block, a duplicate item and a
    # second first=yes refused before any byte changes, one atomic replace
    # proved by a read-back equal to the prediction, and a dry run that
    # writes nothing. Without it the register only grows by hand.
    # (AC-DEBTA1..AC-DEBTA6 pre-registered in state/queue/tech.md as the
    # R2248 a seed BEFORE the code existed.)
    ("os-debt-append",
     os.path.join("..", "os", "test_debt_append.py"), 6),
    # R2600: a note segment must grow INSIDE the note field and never
    # after a scalar one - the R2598/R2599 appenders wrote at the end of
    # the row, so a trailing first=yes swallowed the text and the whole
    # register became unparseable (debt_gate exit 3 every round). This
    # writer grows note and refuses when the composed row would not
    # parse through the shipped law.
    # (AC-DRNA1..AC-DRNA6 pre-registered in state/queue/tech.md as the
    # R2600 seed BEFORE the code existed.)
    ("os-debt-note-append",
     os.path.join("..", "os", "test_debt_note_append.py"), 6),
    # R2601: the matrix document can carry the CURRENT registry truth while
    # its evidence line still names a RUNNER PASS leg, so the six readability
    # suites and the check face are green at once and the battery is no
    # longer deadlocked on a stale document.
    # (AC-EDM1..AC-EDM7 pre-registered in state/queue/tech.md:633 as the
    # R2599 seed BEFORE the code existed; AC-EDM7 added R3150 by the same
    # criteria-first law - a case-variant path to the live document takes the
    # scratch cross-check.)
    ("os-suite-matrix-reconcile",
     os.path.join("..", "os", "test_suite_matrix_reconcile.py"), 15),
    # R3649: the walk bound of the matrix reconciliation - the DECLARED
    # ceiling counts ATTEMPTS so a corrupt pile starves instead of walking
    # past it, skipped candidates are published as unreadable, the accepted
    # leg's rank rides along only when `decoded` cannot imply it, and the
    # --check face names the leg it accepted on its DOC-CURRENT branch.
    # (AC-EDW1..AC-EDW4 pre-registered in src/os/backlog.md at R3649 BEFORE
    # any module byte moved.)
    ("os-suite-matrix-reconcile-walk-bound",
     os.path.join("..", "os", "test_suite_matrix_reconcile_walk_bound.py"),
     11),
    # R2602: the evidence face of the matrix reconciliation - a PASS leg that
    # differs from the leg the document records reads its own word naming BOTH
    # legs, the candidate walk reports what it decoded, a MISSING document can
    # be composed from a --stamp-from source, and a matrix table that is not
    # six cells refuses by header shape instead of reading zero rows.
    # (AC-EDMB1..AC-EDMB6 pre-registered in state/queue/tech.md:634 as the
    # R2601 seed BEFORE the code existed.)
    ("os-suite-matrix-reconcile-evidence-face",
     os.path.join("..", "os", "test_suite_matrix_reconcile_evidence_face.py"),
     7),
    # R2604: the TABLE-SHAPE face of the matrix reconciliation - a separator
    # whose width disagrees with its own header refuses as HEADER-SHAPE
    # naming BOTH widths, a document carrying no matrix table refuses with its
    # own TABLE-MISSING word, the candidate walk is bounded by a DECLARED
    # ceiling and says so, and an explicit --evidence beside a --qa-dir names
    # which source answered.
    # (AC-EDMC1..AC-EDMC6 pre-registered in state/queue/tech.md:636 as the
    # R2602 seed BEFORE the code existed.)
    ("os-suite-matrix-reconcile-table-shape",
     os.path.join("..", "os", "test_suite_matrix_reconcile_table_shape.py"),
     6),
    # R2606: the same reconciliation face extended in place - a separator
    # drawn with any single repeated punctuation character is read as the
    # separator and a width disagreement refuses by HEADER-SHAPE naming BOTH
    # widths, a header with NO separator row refuses with its own
    # SEPARATOR-MISSING word, a ceiling below one candidate refuses by name
    # instead of returning an empty pile, and a document carrying the matrix
    # title more than once refuses by name with the count.
    # (AC-EDMD1..AC-EDMD6 pre-registered in state/queue/tech.md:638 as the
    # R2604 seed BEFORE the code existed.)
    ("os-suite-matrix-reconcile-shape",
     os.path.join("..", "os", "test_suite_matrix_reconcile_shape.py"),
     6),
    # R2637 product face: the composed text is compared with the LANDED bytes
    # in the landing own transport. (AC-EDWT1..AC-EDWT6 pre-registered in
    # state/queue/tech.md:658 at R2596 BEFORE the code existed.)
    ("os-export-composed-landed-face",
     os.path.join("..", "os", "test_export_composed_landed_face.py"),
     6),
    # R2638 word-space face: MIXED, EMPTY and BOM landings each earn their own word.
    # (AC-EDWV1..AC-EDWV6 pre-registered in state/queue/tech.md:659 at R2637
    # BEFORE the code existed.)
    ("os-export-composed-landed-wordspace",
     os.path.join("..", "os", "test_export_composed_landed_wordspace.py"),
     6),
    # R2643 BOM precedence: a BOM landing whose body disagrees, a BOM landing
    # carrying MIXED separators, a UTF-16 BOM and a truncated BOM prefix each
    # earn their own word instead of riding on BOM-LANDING or a content delta.
    # (AC-EDWW1..AC-EDWW6 pre-registered in state/queue/tech.md:660 at R2638
    # BEFORE the code existed.)
    ("os-export-composed-landed-bom-precedence",
     os.path.join("..", "os", "test_export_composed_landed_bom_precedence.py"),
     6),
    # R2646 second wave: a truncated BOM prefix over a MIXED body names BOTH
    # facts in one word, a UTF-16 marker with no body is not a landing, and a
    # BOM-only landing names its empty payload instead of reading clean.
    # (AC-EDWX1..AC-EDWX6 pre-registered in state/queue/tech.md:661 at R2643
    # BEFORE the code existed.)
    ("os-export-composed-landed-bom-precedence-second-wave",
     os.path.join("..", "os",
                  "test_export_composed_landed_bom_precedence_second_wave.py"),
     6),
    # R2649 third wave: a cut over a MIXED body whose HEAD is the composed
    # text names BOTH the cut and the transport in one word, an empty payload
    # carries the composed count it was measured against, a prefix with no
    # body behind it is named as a cut alone, and two markers on one landing
    # are named as both markers instead of one body gap.
    # (AC-EDWY1..AC-EDWY6 pre-registered in state/queue/tech.md:662 at R2646
    # BEFORE the code existed.)
    ("os-export-composed-landed-bom-precedence-third-wave",
     os.path.join("..", "os",
                  "test_export_composed_landed_bom_precedence_third_wave.py"),
     6),
    # R2653 FOURTH WAVE: a UTF-16 body is an EVEN number of bytes, so an odd
    # remnant is named as a short body rather than as a whole landing, that
    # remnant carries the composed count it was measured against, and two
    # markers carrying a body describe that body by its own fields.
    # (AC-EDWZ1..AC-EDWZ6 pre-registered in state/queue/tech.md:663 at R2649
    # BEFORE the code existed.)
    ("os-export-composed-landed-bom-precedence-fourth-wave",
     os.path.join("..", "os",
                  "test_export_composed_landed_bom_precedence_fourth_wave.py"),
     6),
    # R2657: a whole UTF-16 landing is COMPARED with the composed text in its
    # own byte order, so an agreeing one is named apart from a disagreeing one
    # and both counts are published; an odd body behind two markers names BOTH
    # that it sits behind two markers and that it is short while the pinned
    # double-marker word survives; the even two byte body and the UTF-16BE
    # short remnant keep the answers measured at R2653.
    # (AC-EDXA1..AC-EDXA6 pre-registered in state/queue/tech.md:664 at R2653
    # BEFORE the code existed.)
    ("os-export-composed-landed-bom-precedence-fifth-wave",
     os.path.join("..", "os",
                  "test_export_composed_landed_bom_precedence_fifth_wave.py"),
     6),
    # R2659: a UTF-16 body that is the text encoding minus a WHOLE NUMBER of
    # code units is a CUT rather than a whole landing, and the units it lost
    # ride in the answer beside the whole landing it would have been, so a
    # delta is published rather than None. A body that is neither the text nor
    # a head of it keeps the historical word, reports no delta, and NAMES the
    # refusal instead of leaving it silent.
    # (AC-EDXB1..AC-EDXB6 pre-registered in state/queue/tech.md:665 at R2657
    # BEFORE the code existed.)
    ("os-export-composed-landed-bom-precedence-sixth-wave",
     os.path.join("..", "os",
                  "test_export_composed_landed_bom_precedence_sixth_wave.py"),
     6),
    # R2671 seventh wave: the equal-length branch compares BYTES instead of
    # lengths, so a wrong payload of the right size is named apart from a clean
    # landing; the code units a cut lost are named apart from the whole
    # characters it lost, so a lone surrogate half is not counted as one; and
    # a cut that sits behind two markers is named instead of vanishing.
    # (AC-EDXC1..AC-EDXC6 pre-registered in state/queue/tech.md:666 at R2661
    # BEFORE the code existed.)
    ("os-export-composed-landed-bom-precedence-seventh-wave",
     os.path.join("..", "os",
                  "test_export_composed_landed_bom_precedence_seventh_wave.py"),
     6),
    # R2608: the shape law widens once more - a separator drawn with MIXED
    # punctuation is a separator, a matrix title inside a fenced block or a
    # title that introduces no table is not a second title, and a walk that
    # reached its DECLARED ceiling reads CEILING-STARVED instead of sharing
    # RED-LEG with an honest miss.
    # (AC-EDME1..AC-EDME6 pre-registered in state/queue/tech.md:640 as the
    # R2606 seed BEFORE the code existed.)
    ("os-suite-matrix-reconcile-fence",
     os.path.join("..", "os", "test_suite_matrix_reconcile_fence.py"),
     6),
    # R2616: the row law goes FENCE-AWARE and a table is identified by its
    # header text and width instead of by its separator width - so a quoted
    # data row is not a matrix row and the same table repeated without its
    # separator is not a second title.
    # (AC-EDMF1..AC-EDMF6 pre-registered in state/queue/tech.md:646 as the
    # R2608 seed BEFORE the code existed.)
    ("os-suite-matrix-reconcile-fence-rows",
     os.path.join("..", "os", "test_suite_matrix_reconcile_fence_rows.py"),
     6),
    # R2621: the row law goes TABLE-AWARE as well as fence-aware - a data row
    # in a SECOND table is not a matrix row - and the fence law names its own
    # malformations: an opening mark never closed is refused naming its line,
    # and a closing mark shorter than its opening mark is a nested dialect
    # refused naming BOTH widths.
    # (AC-EDMG1..AC-EDMG6 pre-registered in state/queue/tech.md:650 as the
    # R2616 seed BEFORE the code existed.)
    ("os-suite-matrix-reconcile-fence-table",
     os.path.join("..", "os", "test_suite_matrix_reconcile_fence_table.py"),
     6),
    # R2624: a data-shaped row whose CELL COUNT is wrong is ONE non-row, so a
    # single malformed row inside the matrix table undercounts by one instead
    # of collapsing the count to zero (measured 642 -> 0 at R2624 for both a
    # four-cell and a seven-cell row). A genuine header of a SECOND table
    # still ends the first table, and a separator row inside it still neither
    # restarts nor ends it.
    # (AC-EDMH1..AC-EDMH6 pre-registered in state/queue/tech.md:652 as the
    # R2621 seed BEFORE the code existed.)
    ("os-suite-matrix-reconcile-row-shape",
     os.path.join("..", "os", "test_suite_matrix_reconcile_row_shape.py"),
     6),
    # R2630: table membership is decided by the SEPARATOR row a header carries
    # rather than by a digit in its first cell, so a malformed row whose first
    # cell is not numeric is ONE non-row instead of ending the table (measured
    # 643 -> 0 at R2624 and re-measured before this window wrote a byte). A
    # genuine header of a SECOND table still ends the first table and the
    # footer/total row is still a non-row.
    # (AC-EDMI1..AC-EDMI6 pre-registered in state/queue/tech.md:653 as the
    # R2624 seed BEFORE the code existed.)
    ("os-suite-matrix-reconcile-row-membership",
     os.path.join("..", "os", "test_suite_matrix_reconcile_row_membership.py"),
     6),
    # R2633: a SECOND-table header whose separator width disagrees, or that
    # carries no separator at all, used to be read as one non-row and the rows
    # under it were then counted as matrix rows (measured +1 either way at
    # R2630). Such a run now ENDS the first table and is named with both
    # widths, or with the absent separator.
    # (AC-EDMJ1..AC-EDMJ6 pinned in state/queue/tech.md:654 at R2630 BEFORE
    # the code existed.)
    ("os-suite-matrix-reconcile-second-table-separator",
     os.path.join("..", "os",
                  "test_suite_matrix_reconcile_second_table_separator.py"),
     6),
    # R2253: a claimable queue row must name its criteria prefix, so
    # pre-registration is a gate instead of a habit. The row law is
    # imported from queue_floor rather than rewritten, two declaration
    # forms are accepted and only those two, gated rows are exempt but
    # still reported, and every refusal carries a file and a line.
    # (AC-QROW1..AC-QROW6 pre-registered in state/queue/tech.md as the
    # R2248 b seed BEFORE the code existed.)
    ("os-queue-row",
     os.path.join("..", "os", "test_queue_row.py"), 6),
    # R2255: the claim-to-file link becomes a reading - a round that says
    # SUITE PASS in its own log item must have a qa/ file naming that exact
    # round token, so a passing claim can no longer stand on prose alone.
    # (AC-RQE1..AC-RQE6 pinned in state/queue/tech.md as the R2248 c seed
    # BEFORE the code existed; the AC-REV prefix that seed suggested was
    # already occupied by other criteria families, so AC-RQE was registered
    # instead - disclosed, no criterion relaxed.)
    ("os-round-evidence",
     os.path.join("..", "os", "test_round_evidence.py"), 10),
    # R2257: the round sequence becomes a reading - the tick, the log items'
    # own round labels and the queue's done stamps are compared, so a skipped
    # round, a reused label or a label that goes backwards can no longer hide
    # behind a log that looks the same either way.
    # (AC-SEQ1..AC-SEQ6 pinned in state/queue/tech.md as the R2248 d seed
    # BEFORE the code existed.)
    # R3170: a UTF-8 BOM on a tracked source file is invisible to the plain
    # reader every source gate uses - utf-8 keeps the U+FEFF and ast.parse then
    # refuses the WHOLE file - and the defect bit twice before this face
    # existed (R3164 made reconcile_all.py unparseable that way, and
    # registry_counter_census lost four rows to the same cause). The universe
    # is the git index for *.py, the law is three bytes at byte 0, and nothing
    # is ever written.
    # (AC-SBS1..AC-SBS6 pinned in src/os/backlog.md as the R3170 PIN row
    # BEFORE the code existed.)
    ("os-source-bom",
     os.path.join("..", "os", "test_source_bom_scan.py"), 6),
    # R3177: the closeout gate learns the carrier it reads through - the state
    # waterline and the canonical layout already ship as readers in
    # logs_toolkit, but nothing asked them at closeout, so a 13829B breach that
    # could not even be folded (E_STATE_LAYOUT) stayed invisible for dozens of
    # rounds. A non-canonical layout and an over-line carrier with no fold
    # window refuse by name; an over-line carrier that is foldable stays green
    # and publishes its debt on a CARRIER row below the pinned PASS line.
    # (AC-WLG1..AC-WLG6 pinned in src/os/backlog.md as the R3177 PIN row
    # BEFORE the code existed.)
    ("os-closeout-carrier",
     os.path.join("..", "os", "test_closeout_carrier.py"), 6),
    ("os-state-seq",
     os.path.join("..", "os", "test_state_seq.py"), 8),
    # R2259: a seed's face name must be provably unoccupied before it lands -
    # the HEAD revision and the working tree (uncommitted + untracked) are
    # grepped literally, the counts reconcile, and any hit refuses to seed.
    # (AC-SAN1..AC-SAN5 pinned in state/queue/tech.md as the R2248 e seed
    # row BEFORE the code existed.)
    ("os-seed-anchor",
     os.path.join("..", "os", "test_seed_anchor.py"), 5),
    # R2261: the per-round evidence ritual becomes one callable - double run,
    # criterion digest, single-writer utf-8 LF body, adjacent batch and live
    # line, refusing before any file is created when a leg is red.
    # (AC-EVC1..AC-EVC6 pinned in state/queue/tech.md as the R2259 seed row
    # BEFORE the code existed.)
    ("os-evidence-capture",
     os.path.join("..", "os", "test_evidence_capture.py"), 6),
    # R2263: the queue-only residue that state_seq reports is split against a
    # declared log-window floor into FOLDED (aged out of the log window) and
    # NEVER-LOGGED (a round that claimed a queue row and left no log item), so
    # a silently dropped ledger line cannot hide behind a residue count that
    # looks honest either way.
    # (AC-QOC1..AC-QOC6 pinned in state/queue/tech.md as the R2257 seed row
    # BEFORE the code existed.)
    ("os-queue-only",
     os.path.join("..", "os", "test_queue_only_reconcile.py"), 6),
    # R2265: the queue-only floor as a dated declaration. Its live reading
    # derived that floor from the log's own smallest label, which is blind at
    # the window bottom edge; a declared and dated floor can only move through
    # a new declaration row, and a silent forward bump is DRIFT.
    # (AC-LFL1..AC-LFL6 pinned in state/queue/tech.md as the R2263 seed row
    # BEFORE the code existed.)
    ("os-log-floor",
     os.path.join("..", "os", "test_log_floor.py"), 6),
    # R2266: the declared floor as the only source of a floor. The pinned
    # declaration had no consumer, so the file could read PINNED while every
    # split used a caller literal; the resolver joins the two faces, hands back
    # no floor on a refusal, and names a disagreement instead of assuming it.
    # (AC-FDL1..AC-FDL6 pinned in state/queue/tech.md as the R2265 seed row
    # BEFORE the code existed.)
    ("os-queue-floor-decl",
     os.path.join("..", "os", "test_queue_floor_decl.py"), 6),
    # R2269: the declared floor finally has a consumer - the splitter takes it
    # from queue_floor_decl.resolve instead of a caller literal, refuses a
    # declaration that is not PINNED, and refuses two sources of truth.
    # (AC-QFW1..AC-QFW6 pinned in state/queue/tech.md as the R2266 seed row
    # BEFORE the code existed.)
    ("os-queue-only-floor-wire",
     os.path.join("..", "os", "test_queue_only_floor_wire.py"), 6),
    # R2267: the register names a first=yes row for the next window, but
    # nothing stopped a window from simply not reading it. The gate answers
    # that one question and fails closed on a missing register instead of
    # reading "nothing owed" out of an absent file.
    # (AC-DGT1..AC-DGT5 pinned in state/queue/tech.md as the R2248 f seed row
    # BEFORE the code existed.)
    ("os-debt-gate",
     os.path.join("..", "os", "test_debt_gate.py"), 5),
    # R3162: the register can carry an OPEN row whose named work already
    # shipped and nothing said so - debt_gate names only the first=yes row and
    # debt_register ages by windows, so "landed long ago" and "still owed"
    # read the same. This reader judges each open row by its OWN item round
    # against two shipped evidence faces (live/archived round labels and qa/
    # files) and never promotes a missing measurement to STALE.
    # (AC-DSRC1..AC-DSRC6 pinned in state/queue/tech.md as the R2524 seed row
    # BEFORE the code existed; AC-DSRC2 JUDGED-CHANGED at R3162 with the
    # measured false-positive reason on the board. AC-DSRC7 pinned on the board
    # at R3163 BEFORE the three-way bracket split landed.)
    ("os-debt-stale-open",
     os.path.join("..", "os", "test_debt_stale_open_scan.py"), 7),
    # R2270: which queue row comes FIRST becomes a reading. queue_floor counts
    # claimable rows and queue_row gates their prefix, but the top deliverable
    # row was still re-derived by hand every window; this reader names the head
    # (file order, first claimable row that declares criteria), every skipped
    # row with its reason, and an honest NO-HEAD.
    # (AC-QHD1..AC-QHD6 pinned in state/queue/tech.md as the R2267 seed row
    # BEFORE the code existed.)
    ("os-queue-head",
     os.path.join("..", "os", "test_queue_head.py"), 6),
    # R2272: the four post-battery sections (matrix regen+read-back, fingerprint
    # chain, runner profile, writer census) are one callable instead of the
    # forty-two per-round copies battery_followup_R1999.._R2271, each of which
    # re-implemented the same sequence and differed only by evidence path and
    # label, so a defect fixed in one copy stayed broken in the next. The matrix
    # section regenerates into a private temp copy and byte-compares it: a
    # mismatch is a FAIL naming BOTH byte counts and the shipped doc is never
    # silently rewritten.
    # (AC-BFU1..AC-BFU6 pinned in state/queue/tech.md as the R2250 seed row
    # BEFORE the code existed.)
    ("os-battery-followup",
     os.path.join("..", "os", "test_battery_followup.py"), 7),
    # 6 -> 7 at R3103: AC-BFU7 pins the TREE-FACE EXEMPTION on disk (the worlds
    # carry no tree input, the gate faces refuse them by name, the carriers are
    # read from the shipped sources) instead of carrying it as "next round".
    # R2366: battery_followup answered a bare --help with E_BFU_BAD_ARGS at
    # exit 5 while this runner answers --help as a QUESTION at exit 0 under the
    # R2362 runner_arg_guard contract, so one CLI lied to an operator asking how
    # to use it. The wire renders usage from TWO imported contracts - this
    # runner CLI_CONTRACT (through the guard own importer) and the follow-up
    # parser own tables - so the help text cannot drift from either CLI, while
    # every other exit code and printed line stays byte-identical.
    # (AC-BFH1..AC-BFH6 pinned in state/queue/tech.md line 412 at R2365 BEFORE
    # the code existed.)
    ("os-battery-followup-help-wire",
     os.path.join("..", "os", "test_battery_followup_help_wire.py"), 6),
    # R2274: debt_append gave the register a writer for OPEN rows, but closing
    # one is still hand surgery - a window edits "- [ ]" to "- [x]" and types
    # closed=R<n> by hand, so a wrong stamp or a closed row that keeps
    # first=yes stays invisible until debt_register refuses the whole file.
    # This callable closes exactly one row by item and proves the result
    # through the register own parser and counter.
    # (AC-DEBC1..AC-DEBC6 pinned in state/queue/tech.md as the R2251 seed row
    # BEFORE the code existed.)
    ("os-debt-close",
     os.path.join("..", "os", "test_debt_close.py"), 6),
    # R2290: debt_register checks each row's shape and allows at most one
    # open first=yes, but never checks that an ITEM appears once - the live
    # register carries reconcile-battery-and-matrix on two done rows, so
    # "what does the register say about this item" depends on which
    # duplicate a reader happens to take. This reader reports every
    # duplicate with all its rows and separates live debt carried twice
    # (DUP-OPEN) from history kept twice (DUP-DONE).
    # (AC-DIU1..AC-DIU6 pinned in state/queue/tech.md as the R2274 seed row
    # BEFORE the code existed.)
    ("os-debt-item-unique",
     os.path.join("..", "os", "test_debt_item_unique.py"), 6),
    # R2276: the pre-registration gate has always reported 9 undeclared
    # claimable rows and every one of them predates the law, so the reading
    # could never go green except by rewriting history or silently widening
    # the gate. This adds the third way: an ACCEPTED exemption declared in one
    # file, keyed by a stable row identity instead of a line number, carrying
    # a dated reason and an optional expiry, and reported back as exempt_today
    # against still_debt. The gate itself is imported, never re-implemented.
    # (AC-QRX1..AC-QRX6 pinned in state/queue/tech.md as the R2253 seed row
    # BEFORE the code existed.)
    ("os-queue-row-exempt",
     os.path.join("..", "os", "test_queue_row_exempt.py"), 6),
    # R2278: queue_row gates every claimable OPEN row on naming its criteria
    # prefix and says nothing about a row that is already closed, so a done
    # row could land with no window stamp, with a stamp naming no window, or
    # with a round earlier than the round the row was opened in. This reads
    # the done rows of the three queues and makes the trace a check: only a
    # resolved window counts, a date alone does not (several rounds share a
    # day), and a stamp that predates its own seed round is refused with both
    # rounds named. The row law is imported from queue_floor.
    # (AC-QDS1..AC-QDS6 pinned in state/queue/tech.md as the R2255 seed row
    # BEFORE the code existed.)
    ("os-queue-done-stamp",
     os.path.join("..", "os", "test_queue_done_stamp.py"), 6),
    # R2280: the window-stamp gate reports 380 live closed rows as debt and
    # every one of them predates the law, so the reading can never go green
    # without rewriting history or widening the gate into a blind spot. This
    # reads an ACCEPTED exemption from one pinned file keyed by a stable row
    # identity, carries a dated reason and an optional expiry, reports
    # exempt_today against still_debt, and refuses to read a malformed or
    # ambiguous declaration. The gate itself is imported, never re-derived.
    # (AC-SEX1..AC-SEX6 pinned in state/queue/tech.md as the R2278 seed row
    # BEFORE the code existed.)
    ("os-queue-done-stamp-exempt",
     os.path.join("..", "os", "test_queue_done_stamp_exempt.py"), 6),
    # R2282: the legacy per-round evidence pile cannot be retired on a hunch.
    # One read-only reader classifies each of the five ritual legs PRESENT /
    # MISSING / DIFFERENT by static analysis, so retirement becomes one script
    # at a time with evidence instead of a bulk delete.
    # (AC-EVP1..AC-EVP6 pinned in state/queue/tech.md as the R2261 seed row
    # BEFORE the code existed.)
    ("os-evidence-parity",
     os.path.join("..", "os", "test_evidence_parity.py"), 6),
    # R2296: parity says whether a legacy copy still performs the whole ritual,
    # which is not enough to delete one. One read-only map reports per script
    # the qa evidence paths it declares, every path two scripts both claim
    # (naming both scripts and the declaration line) and the cited outputs no
    # script declares, so retiring a script no longer silently deletes a file
    # another author owns or breaks a citation the record still depends on.
    # (AC-EOM1..AC-EOM6 pinned in state/queue/tech.md as the R2282 seed row
    # BEFORE the code existed.)
    ("os-evidence-output-map",
     os.path.join("..", "os", "test_evidence_output_map.py"), 6),
    # R2284: the declared-floor reading names rounds that stamped a queue row
    # and left no log item, and triaging one was still a hand grep. One
    # read-only locator answers which queue rows carry a round's done stamp -
    # file, line, row head and whether the row is closed - with the stamp law
    # imported from state_seq and the row-closed law from queue_floor.
    # (AC-SLC1..AC-SLC6 pinned in state/queue/tech.md as the R2269 seed row
    # BEFORE the code existed.)
    ("os-stamp-locator",
     os.path.join("..", "os", "test_stamp_locator.py"), 6),
    # R2298: state_seq names the residue (rounds that stamped a queue row and
    # left no log item) and stamp_locator locates ONE round's stamp, so
    # triaging the residue was still N hand greps. One read-only reader joins
    # the two and separates a stamp on a CLOSED row (delivery evidence) from a
    # stamp on an OPEN row (proves nothing), so a NEVER-LOGGED reading becomes
    # one table. Residue list imported from state_seq, hit scan from
    # stamp_locator. (AC-SRS1..AC-SRS6 pinned in state/queue/tech.md as the
    # R2284 seed row BEFORE the code existed.)
    ("os-stamp-residue",
     os.path.join("..", "os", "test_stamp_residue.py"), 6),
    # R2286: queue_head answers WHICH row comes first but cannot know a row is
    # undeliverable for a MACHINE reason. One declared file plus a reader that
    # joins it with the head reading names the first claimable row this host is
    # NOT blocked from, keyed by a stable row identity instead of a line.
    # (AC-MGT1..AC-MGT6 pinned in state/queue/tech.md as the R2270 seed row
    # BEFORE the code existed.)
    ("os-machine-gate",
     os.path.join("..", "os", "test_machine_gate.py"), 6),
    # R2300: machine_gate reports an INERT declaration but cannot say WHY it
    # stopped matching - a row whose text was edited and a row that was
    # deleted both read as the same inert entry with no line. One read-only
    # reader takes the prefix of every inert identity, looks for rows still
    # carrying it, and names DRIFT (old identity, new identity, both lines,
    # shared prefix) or GONE (prefix, no line), so repairing the declaration
    # stops being a hand grep. (AC-GDR1..AC-GDR6 pinned in state/queue/tech.md
    # as the R2286 seed row BEFORE the code existed.)
    ("os-gate-drift",
     os.path.join("..", "os", "test_gate_drift.py"), 6),
    # R2314: gate_decl_append validated an identity only as a non-empty unique
    # string, so a bare placeholder no row carries was planned as a brand-new
    # declaration while the true duplicate was refused. One reader resolves
    # every declared identity against the live rows as MATCHED, UNMATCHED or
    # AMBIGUOUS, level-tagged and never judging claimability, so the writer can
    # ask that reader instead of owning a second address law. (AC-GDI1..AC-GDI6
    # pinned in state/queue/tech.md as the R2313 seed row BEFORE the code.)
    ("os-gate-decl-identity",
     os.path.join("..", "os", "test_gate_decl_identity.py"), 6),
    # R2315: the writer owned its own permissive address rule, so "--identity -"
    # was planned as a brand-new declaration while the R2314 reader resolved
    # the same text AMBIGUOUS over four carriers. The wire asks that reader
    # first: UNMATCHED and AMBIGUOUS refuse before any byte with the reader
    # state and its carrier lines, MATCHED stays a duplicate refusal, and only
    # a MATCHED identity reaches gate_decl_append.plan. (AC-GDIW1..AC-GDIW6
    # pinned in state/queue/tech.md as the R2314 seed row BEFORE the code.)
    ("os-gate-decl-identity-wire",
     os.path.join("..", "os", "test_gate_decl_identity_wire.py"), 6),
    # R2317: the declaration could gain an entry but never lose one, so a
    # completed row left its blocker declared forever and only a hand edit
    # could retire it; the writer asks machine_gate own live reading and
    # refuses an entry that is still blocking. (AC-GDRT1..AC-GDRT6 pinned
    # in state/queue/tech.md as the R2312 seed row BEFORE the code.)
    ("os-gate-decl-retire",
     os.path.join("..", "os", "test_gate_decl_retire.py"), 6),
    # R2319: gate_decl_retire asked machine_gate's candidate reading, which only
    # ever sees a CLAIMABLE row, so an entry whose row exists but carries no
    # criteria prefix read PLANNED for retirement while it was still the truth;
    # the wire asks gate_decl_identity first and only an UNMATCHED identity
    # reaches the retire plan. (AC-GDRTW1..AC-GDRTW6 pinned in
    # state/queue/tech.md as the R2317 seed row BEFORE the code.)
    ("os-gate-decl-retire-wire",
     os.path.join("..", "os", "test_gate_decl_retire_wire.py"), 6),
    # R2321: the retire wire refused every MATCHED identity, so a declared
    # blocker whose row was COMPLETED could never be retired - the gated and
    # the done fixture refused identically. The scope reading hands the plan
    # only a matched DONE row or an UNMATCHED identity. (AC-GDRTS1..AC-GDRTS6
    # pinned in state/queue/tech.md as the R2319 seed row BEFORE the code.)
    ("os-gate-decl-retire-scope",
     os.path.join("..", "os", "test_gate_decl_retire_scope.py"), 6),
    # R2331: three readers each hold one third of the retirement question and
    # nothing joined them, so deciding to delete an evidence copy meant holding
    # the conjunction in one head. retire_candidate asks the audit, the map and
    # the parity scan (all imported) and answers RETIRE-READY only when every
    # condition holds, else OWNED with the one blocking reason. (AC-RET1..
    # AC-RET6 pinned in state/queue/tech.md as the R2308 seed row BEFORE the
    # code.)
    ("os-retire-candidate",
     os.path.join("..", "os", "test_retire_candidate.py"), 6),
    # R2333: retire_candidate names the copies that are safe to retire, but
    # nothing can act on that reading, so an accepted retirement is a RECORD
    # with a window (state/queue/retire_accept.json) read back against the
    # live resolver - ACCEPTED / EXPIRED / UNMATCHED / STALE-DECISION, exactly
    # one class per entry, and the module never deletes a script.
    # (AC-RAC1..AC-RAC6 pinned in state/queue/tech.md as the R2331 seed row
    # BEFORE the code.)
    ("os-retire-accept",
     os.path.join("..", "os", "test_retire_accept.py"), 6),
    # R2348: retire_accept RECORDS that six evidence copies are safe to retire
    # and nothing can act on the record, so the acting step is a MOVE into the
    # gitignored quarantine path (media/quarantine/R<nnnn>/): the class and the
    # live verdict are imported, the dry run is the default and proves it moved
    # nothing by a whole-tree digest, only an ACCEPTED entry is movable, an
    # executed apply is one os.replace whose per-file digest map shows exactly
    # two changed paths, and the module carries no delete path at all.
    # (AC-RAP1..AC-RAP6 pinned in state/queue/tech.md as the R2333 seed row
    # BEFORE the code.)
    ("os-retire-apply",
     os.path.join("..", "os", "test_retire_apply.py"), 6),
    # R2350: the triage declaration HEAD claim ("declared_by R2331 ... until
    # R2350") is measured against the entries it claims to speak for - the
    # declaration and the status vocabulary come from residue_triage, an entry
    # whose declared_by or until outgrew the head reads HEAD-STALE naming both
    # rounds and both windows with the first break in entry order, a matching
    # head reads HEAD-CURRENT, a missing declaration reads UNPINNED, and the
    # module writes nothing and reads no clock.
    # (AC-RTD1..AC-RTD6 pinned in state/queue/tech.md as the R2335 seed row
    # BEFORE the code.)
    ("os-residue-triage-decl-reason",
     os.path.join("..", "os", "test_residue_triage_decl_reason.py"), 6),
    # R2351: the triage declaration head could only be renewed by hand, which
    # is exactly how it aged (R2350 measured eleven appends behind a R2331
    # head). This writer renews only what it MEASURED: the entry set, the
    # statuses and the live residue come from residue_triage and the head
    # claim from residue_triage_decl_reason, the dry run is the default and
    # writes no byte, a renewal is refused when an entry disagrees with the
    # live reading / a live residue round is undeclared / the round would
    # predate an entry, and the executed renewal is one atomic splice that
    # leaves every entry byte-identical and proves its own predicted size.
    # (AC-RTRH1..AC-RTRH6 pinned in state/queue/tech.md as the R2350 seed row
    # BEFORE the code.)
    ("os-residue-triage-head-renew",
     os.path.join("..", "os", "test_residue_triage_head_renew.py"), 6),
    # R2353: the declaration grew a writer for NEW entries and a writer for
    # the HEAD, but an entry whose round left the live residue stayed in the
    # declared set forever and only a hand edit could remove it. The retire
    # writer plans by number in a dry run, refuses any round the live reading
    # still carries, and executes one atomic splice that leaves every
    # surviving entry and the head byte-identical.
    # (AC-RTER1..AC-RTER6 pinned in state/queue/tech.md as the R2351 seed row
    # BEFORE the code.)
    ("os-residue-triage-entry-retire",
     os.path.join("..", "os", "test_residue_triage_entry_retire.py"), 6),
    # R2302: followup_history reports 61 non-canonical evidence names as
    # IGNORED, so a failure leg or a correction retry written under a variant
    # name stays invisible while the canonical leg of the same round reads
    # green. evidence_variants pairs each variant with its canonical round and
    # calls it DUPLICATE or DISTINCT by content digest. (AC-EVR1..AC-EVR6
    # pinned in state/queue/tech.md as the R2288 seed row BEFORE the code.)
    ("os-evidence-variants",
     os.path.join("..", "os", "test_evidence_variants.py"), 6),
    # R2303: followup_history judges a round from its canonical leg alone and
    # reports the law-mandated `-retry` leg as IGNORED, so a round whose first
    # battery went RED and whose retry went GREEN reads INCOMPLETE forever
    # (measured live at R2289 and R2277). One read-only joiner resolves the
    # canonical leg plus every retry leg in retry order, takes the round
    # verdict from the LAST leg while reporting every earlier leg with its own
    # runner line, and refuses a retry leg that has no canonical leg.
    # (AC-FRTL1..AC-FRTL6 pinned in state/queue/tech.md as the R2289 seed row
    # BEFORE the code existed.)
    ("os-followup-retry-legs",
     os.path.join("..", "os", "test_followup_retry_legs.py"), 6),
    # R2325: the joiner fixed ONE round, but the aggregate the house prints
    # still judged every round from its canonical leg alone, so a round
    # recovered by a green retry was counted red and the aggregate could never
    # read ALL-CLEAN while any recovered round existed (live at R2303:
    # rounds=427 red=412 with four retried rounds). One reading over the whole
    # directory takes the per-round verdict from the LAST leg and splits the
    # rounds into green / recovered / unfixed / regressed, with recovered and
    # unfixed partitioning the rounds whose canonical leg is not PASS.
    # (AC-FRH1..AC-FRH6 pinned in state/queue/tech.md as the R2303 seed row
    # BEFORE the code existed.)
    ("os-followup-retry-history",
     os.path.join("..", "os", "test_followup_retry_history.py"), 6),
    # R2305: exempt_review ages every accepted entry against a window that
    # arrives as a per-call argument, so two reviewers can read the SAME
    # declaration as FRESH and STALE on the same day and neither reading is
    # wrong. One pinned state/review_window.json plus a resolver that accepts
    # exactly one shape, refuses a future declaration before it is used, reads
    # a silent window bump as DRIFT with both rounds named, and hands back NO
    # window for any unreadable or drifting state.
    # (AC-RWD1..AC-RWD6 pinned in state/queue/tech.md as the R2292 seed row
    # BEFORE the code existed.)
    ("os-review-window",
     os.path.join("..", "os", "test_review_window.py"), 6),
    # R2327: the pinned review window had no consumer - exempt_review still
    # aged every entry against a per-call --window whose only default lived in
    # the CLI, so a PINNED declaration and the actual age readings could
    # disagree invisibly. The window now comes from review_window_decl.resolve
    # through review_window_wire, an UNPINNED / DRIFT / refused declaration
    # refuses before any entry is aged with zero counts, an explicit --window
    # with --window-from-declaration is refused as two sources of truth, and
    # the same pinned window leaves the FRESH/STALE rows byte-identical.
    # (AC-RWW1..AC-RWW6 pinned in state/queue/tech.md as the R2305 seed row
    # BEFORE the code existed.)
    ("os-review-window-wire",
     os.path.join("..", "os", "test_review_window_wire.py"), 6),
    # R2359: review_window_history reads the declarations LIST as a history but
    # nothing consumed it - the wire asked review_window_decl.resolve only, and
    # that resolver compares the last row against the top-level window while
    # being blind to the order of the rows, so exempt_review could age entries
    # against a window taken from a list whose own declared_by rewinds. The
    # wire now asks the history FIRST and refuses E_RWHW_DECL_HISTORY naming
    # both rounds, keeps UNPINNED/DRIFT byte-identical to the resolver's own
    # code and words, and reports a legal move with every move named.
    # (AC-RWHW1..AC-RWHW6 pinned in state/queue/tech.md as the R2345 seed row
    # BEFORE the guard existed.)
    ("os-review-window-history-wire",
     os.path.join("..", "os", "test_review_window_history_wire.py"), 6),
    # R2371: the history guard landed on the DECLARED path only, so
    # `exempt_review --window N` still aged every entry against a list that
    # is not a history. The argument path now asks the same reader first and
    # refuses a provable rewind with the declared path's own
    # E_RWHW_DECL_HISTORY, while a monotonic, UNPINNED or DRIFT declaration
    # keeps its reading byte-identical.
    # (AC-RWAG1..AC-RWAG6 pinned in state/queue/tech.md as the R2359 seed row
    # BEFORE the guard existed.)
    ("os-review-window-wire-argument-guard",
     os.path.join("..", "os", "test_review_window_wire_argument_guard.py"), 6),
    # R2381: the same declarations list is read by the DECLARED path
    # (review_window_wire.window_report) and the ARGUMENT path
    # (review_window_wire_argument_guard.reading), and each was proved only on
    # its own fixtures, so a future edit to either law could split the pair in
    # silence. One parity hands the same file to both faces and says
    # PARITY-AGREES or PARITY-DISAGREES naming both codes, asking only the one
    # question they share: does this list rewind?
    # (AC-RWGP1..AC-RWGP6 pinned in state/queue/tech.md as the R2371 seed row
    # BEFORE the code existed.)
    ("os-review-window-guard-parity",
     os.path.join("..", "os", "test_review_window_guard_parity.py"), 6),
    # R2310: stamp_residue reports the whole stamped-but-never-logged residue
    # as one table, but every reviewed round stays in it forever, so the same
    # 185 rows are re-triaged by hand every window. One pinned
    # state/residue_triage.json plus a reader that imports the live residue
    # list and its statuses from stamp_residue itself, reads an entry for a
    # round outside the live list as inert, names both readings on a status
    # disagreement, hands a round back to the debt at its until round, and
    # reads a missing declaration as UNPINNED with the full debt.
    # (AC-RTR1..AC-RTR6 pinned in state/queue/tech.md as the R2298 seed row
    # BEFORE the code existed.)
    ("os-residue-triage",
     os.path.join("..", "os", "test_residue_triage.py"), 6),
    # R2312: state/machine_gates.json has a reader and a drift reader but no
    # writer, so adding or repairing a blocker means editing JSON by hand -
    # which is how an identity gets a stale digest or a capability typo that
    # only fails when the batch runs. One writer takes identity/capability/
    # reason, validates them against machine_gate's own vocabulary, refuses a
    # duplicate identity and a second declaration header BEFORE any byte
    # changes, splices one entry into the gates array as text (so a
    # pre-existing entry stays byte-intact), re-parses the post text through
    # machine_gate.read_declaration_text and proves one new entry, and is a
    # dry run by default with a predicted byte delta, one atomic os.replace,
    # a read-back byte proof and no temp residue.
    # (AC-GDA1..AC-GDA6 pinned in state/queue/tech.md as the R2300 seed row
    # BEFORE the code existed.)
    ("os-gate-decl-append",
     os.path.join("..", "os", "test_gate_decl_append.py"), 6),
    # R2288: the four post-battery sections run as one callable but their
    # HISTORY was prose - a section that failed then passed in the same log
    # read like one that never failed, and a round whose follow-up never ran
    # read like a green round. One read-only reader over the reconcile logs
    # parses SECTION/VERDICT in R-number order, names ABSENT sections and
    # INCOMPLETE rounds, and refuses an unreadable pile or a duplicate round.
    # (AC-FHY1..AC-FHY6 pinned in state/queue/tech.md as the R2272 seed row
    # BEFORE the code existed.)
    ("os-followup-history",
     os.path.join("..", "os", "test_followup_history.py"), 6),
    # R2357: followup_history parses a SECTION line under ANY name and then
    # never looks at it again, so a log carrying an older or a future ritual
    # name was neither reported nor refused (measured at R2343 on the live
    # log). One read-only reader derives each round's reading from the log
    # alone (FOREIGN-SECTION / VOCABULARY-CLEAN, disjoint and exhaustive) and
    # keeps a directory census so a ritual rename is a set difference.
    # (AC-FSF1..AC-FSF6 pinned in state/queue/tech.md as the R2343 seed row
    # BEFORE the code existed.)
    # R2370: the foreign-section reader finally has a CONSUMER - the follow-up
    # matrix section asks it FIRST, so a pile carrying a SECTION name the ritual
    # does not own REFUSES the section, naming the rounds and the names, before
    # any matrix byte is rendered; a clean pile keeps the matrix byte-identical;
    # and a census disagreement is reported even when every round reads clean.
    # (AC-FSFW1..AC-FSFW6 pinned in state/queue/tech.md as the R2357 seed row
    # BEFORE the code existed.)
    ("os-followup-section-foreign-wire",
     os.path.join("..", "os", "test_followup_section_foreign_wire.py"), 6),
    # R2380: that wire guarded a FIXED pile - it took the evidence path the
    # caller named and then read the literal directory 'qa', so a matrix built
    # from any other pile was protected by a reading of a pile it was not
    # comparing. One pure module now derives the guarded pile from the evidence
    # path, so the refusal and the matrix always describe the same logs and an
    # evidence path under qa keeps the old reading byte for byte.
    # (AC-FGES1..AC-FGES6 pinned in state/queue/tech.md as the R2370 seed row
    # BEFORE the code existed.)
    ("os-followup-guard-evidence-scope",
     os.path.join("..", "os", "test_followup_guard_evidence_scope.py"), 6),
    ("os-followup-section-foreign",
     os.path.join("..", "os", "test_followup_section_foreign.py"), 6),
    # R2292: queue_row_exempt records an acceptance once and nothing ever
    # looks at it again, so a waiver granted while the world looked one way
    # quietly becomes permanent. One read-only reviewer ages every declared
    # entry against a passed round, names each one at or beyond the window
    # with BOTH rounds, and refuses a declared round later than the round
    # being checked.
    # (AC-EXR1..AC-EXR6 pinned in state/queue/tech.md as the R2276 seed row
    # BEFORE the code existed.)
    ("os-exempt-review",
     os.path.join("..", "os", "test_exempt_review.py"), 6),
    # R2294: the accepted-stamp declaration read from BOTH sides - a declared
    # entry matching no live debt row (MISSING) and a live debt row carrying no
    # entry (UNDECLARED) are listed with their own locators, the split
    # reconciles with the reader own exempt/unmatched numbers before a verdict
    # is issued, and nothing is ever rewritten.
    # (AC-SER1..AC-SER6 pinned in state/queue/tech.md as the R2280 seed row
    # BEFORE the code existed.)
    ("os-stamp-exempt-review",
     os.path.join("..", "os", "test_stamp_exempt_review.py"), 6),
    # R2307: accepting a NEW closed row written instead of hand-typed - the
    # entry is rendered in the declaration own shape and validated BY THE
    # READER, the live (queue, identity) join is the reviewer own, a missing
    # row / duplicate pair / ambiguous pair each refuse before any byte
    # changes, a dry run predicts the exact post size, and an executed append
    # is one atomic replace proved by read-back with no temp residue.
    # (AC-SAP1..AC-SAP6 pinned in state/queue/tech.md as the R2294 seed row
    # BEFORE the code existed.)
    ("os-stamp-exempt-append",
     os.path.join("..", "os", "test_stamp_exempt_append.py"), 6),
    # R2307: the declaration can grow and its rot is named, but nothing could
    # retire an entry - a MISSING or EXPIRED entry stayed in the file forever.
    # The retire set is derived from the reviewer own MISSING list and the
    # reader own EXPIRED status, a dry run names every entry it would drop,
    # the splice keeps every surviving entry byte-identical and in order, the
    # post text is validated through the shipped reader with the exact
    # expected count, and an executed prune is one atomic replace proved by
    # read-back with no temp residue.
    # (AC-SEPR1..AC-SEPR6 pinned in state/queue/tech.md as the R2307 seed row
    # BEFORE the code existed.)
    ("os-stamp-exempt-prune",
     os.path.join("..", "os", "test_stamp_exempt_prune.py"), 6),
    # R2335: the residue triage declaration can be pinned, but accepting ONE
    # more round meant re-running the R2310 regeneration helper, which
    # rewrites every entry from the live reading and therefore silently
    # absorbs a DISAGREES into a TRIAGED entry. One dated append is now its
    # own operation: the loader and every status are imported from
    # residue_triage, a duplicate refuses by naming the existing entry, a
    # live disagreement refuses naming BOTH statuses, an until earlier than
    # its own declared_by refuses, and the write is a raw-text splice that
    # leaves every other entry byte-identical.
    # (AC-RTA1..AC-RTA6 pinned in state/queue/tech.md as the R2310 seed row
    # BEFORE the code existed.)
    ("os-residue-triage-append",
     os.path.join("..", "os", "test_residue_triage_append.py"), 6),
    # R2369: the single-entry append refuses to leave any residue round
    # undeclared, so a fold that creates several residue rounds at once
    # (measured at R2355: fold 640 created R2345, R2346 and R2348) could
    # not go through the shipped channel. The batch writer accepts every
    # pair in one call, judges the file BEFORE writing, and performs one
    # atomic replace at a proved size.
    # (AC-RTAB1..AC-RTAB6 pinned in state/queue/tech.md as the R2355 seed
    # BEFORE the code existed.)
    ("os-residue-triage-append-batch",
     os.path.join("..", "os", "test_residue_triage_append_batch.py"), 6),
    # R2392: --check used to ask the triage read FIRST, so exactly when that
    # read refused (measured at R2385: --check --round R1755 answered
    # E_RTA_UNREADABLE / E_RTR_DECL_FUTURE and printed no status) the operator
    # got nothing about the round they asked about, while the status face
    # alone read it DELIVERED. The face is now asked before the triage read
    # and a refused check carries its status plus one NOTE line; the --append
    # path never asks the face and its lines stay byte-identical.
    # (AC-ACSP1..AC-ACSP6 pinned in state/queue/tech.md line 449 as the R2385
    # seed BEFORE the code existed.)
    ("os-append-check-status-precedence",
     os.path.join("..", "os", "test_append_check_status_precedence.py"), 6),
    # R2393: the refused --check carried the round's live status but still
    # answered declared_by="-" while its own detail line named the boundary,
    # so the payload and the prose disagreed. The declaration's own head is
    # now derived without aging anything and rides on the refusal.
    # (AC-RCDF1..AC-RCDF6 pinned in state/queue/tech.md line 451 as the R2392
    # seed BEFORE the code existed.)
    ("os-refused-check-declaration-face",
     os.path.join("..", "os", "test_refused_check_declaration_face.py"), 6),
    # R2479: the per-suite cap is ONE declared constant that the headroom
    # instrument reads from this source, and a declared override can buy one
    # slow suite more room without widening the global guard. R2393 leg 3,
    # R2466 leg 2 and R2478 leg 1 each lost a suite to the old flat 300.
    # (AC-RSC1..AC-RSC6 pinned in the R2478 seed row of
    # state/queue/tech.md BEFORE the code existed.)
    ("os-runner-suite-timeout-cap",
     os.path.join("..", "os", "test_runner_suite_timeout_cap.py"), 6),
    # R2395: the 300s per-suite cap is a reading now - each registered
    # suite's own slowest measured leg and the headroom it carries, so a
    # loaded machine is named in a warning band instead of killing a
    # whole battery in silence. (AC-RTH1..AC-RTH6 pinned in
    # state/queue/tech.md line 462 as the R2393 seed BEFORE the code.)
    ("os-runner-suite-timeout-headroom",
     os.path.join("..", "os", "test_runner_suite_timeout_headroom.py"), 6),
    # R2599: the AC-RSC2 override table the runner already applies is now a
    # reading too, so a suite with a declared ceiling is judged against that
    # ceiling instead of the flat global cap. (AC-EDWU1..AC-EDWU6 pinned in
    # state/queue/tech.md line 632 as the R2598 seed BEFORE the code.)
    ("os-runner-suite-timeout-headroom-overrides",
     os.path.join("..", "os", "test_runner_suite_timeout_headroom_overrides.py"),
     6),
    # R2403: the headroom reading only knows suites some leg FINISHED, so the
    # suite that actually killed a battery was the one line the pile never
    # carried - R2393 leg 3 died on ledger/test_apimarket_report_claims.py at
    # exactly 300s and no suite line was ever written for it. A body now reads
    # COMPLETE (its own verdict line), ABORTED (the first registered suite with
    # no suite line, derived not hard-coded) or UNREADABLE, so a dead battery
    # yields a named suite instead of silence.
    # (AC-RAF1..AC-RAF6 pinned in state/queue/tech.md line 474 as the R2395
    # seed BEFORE the code.)
    ("os-runner-abort-face",
     os.path.join("..", "os", "test_runner_abort_face.py"), 6),
    # R3314: the table's own criterion cell (this third column) is graded
    # against each suite's declared EXPECTED_CRITERIA before the first suite
    # starts, so a hand edit that moves one side and forgets the other stops
    # the leg by name. Measured at R3314: 760 rows, 245 declaring suites all
    # agreeing, 463 inheriting the table cell.
    # (AC-RCA6 pinned in src/os/backlog.md as the R3314 PIN row BEFORE this
    # suite and this row existed.)
    ("os-runner-registry-face",
     os.path.join("..", "os", "test_runner_registry_face.py"), 28),
    # R2417: the abort face names the suite a body died on but never whether
    # that abort still matters - measured at R2403 over the real pile, the
    # aborted bodies had no way to be told apart from live debt. A body is now
    # aged against its own round's retry family: SUPERSEDED (a green leg of
    # the same round, both files named), LIVE-ABORT (no green leg), or
    # ORPHAN-ABORT (no canonical round token in the name at all).
    # (AC-RAH1..AC-RAH6 pinned in state/queue/tech.md line 484 as the R2403
    # seed BEFORE the code.)
    ("os-runner-abort-history",
     os.path.join("..", "os", "test_runner_abort_history.py"), 6),
    # R2337: queue_head answers WHICH row comes first, but nothing asked
    # whether that row still needs doing - the head it named this window
    # had shipped at R2315. Every module a claimable row names is now
    # resolved against the tree: DELIVERED needs both the module file and
    # its suite, anything less stays CLAIMABLE, and the head verdict says
    # HEAD-DELIVERED rather than pretending the work is pending.
    # (AC-QOC1..AC-QOC6 pinned in state/queue/tech.md as the R2337 seed
    # row BEFORE the code existed.)
    ("os-queue-occupancy",
     os.path.join("..", "os", "test_queue_occupancy.py"), 6),
    # R2354: the occupancy reading existed but the OFFER never asked it, so
    # queue_head still handed a delivered row to a fresh window. The offer
    # now walks over a DELIVERED row and names the module that shipped it,
    # continues to the next claimable row, and reads ALL-DELIVERED instead
    # of NO-HEAD when every prefixed row has shipped.
    # (AC-QHO1..AC-QHO6 pinned in state/queue/tech.md as the R2337 seed
    # row BEFORE the code existed.)
    ("os-queue-head-delivered",
     os.path.join("..", "os", "test_queue_head_delivered.py"), 6),
    # R2365: the offer walks over a delivered row, but the floor gauge still
    # counted it, so a queue could read FLOOR-MET over rows that already
    # shipped. The wire discounts a DELIVERED row from claimable supply,
    # names it, and leaves every count queue_floor publishes untouched.
    # (AC-FDW1..AC-FDW6 pinned in state/queue/tech.md line 411 at R2354
    # BEFORE the code existed.)
    ("os-queue-floor-delivered-wire",
     os.path.join("..", "os", "test_queue_floor_delivered_wire.py"), 6),
    # R2368: ONE published floor reading. The discount existed since R2365 but
    # the reader every other tool called was still queue_floor.gauge, so two
    # readers answered differently at the same instant and the undiscounted
    # number was the published one. The wire publishes the discounted number
    # with the discounted rows travelling beside it.
    # (AC-QFR1..AC-QFR6 pinned in state/queue/tech.md line 413 at R2365
    # BEFORE the code existed.)
    ("os-queue-floor-reading-wire",
     os.path.join("..", "os", "test_queue_floor_reading_wire.py"), 6),
    # R2296: the output map names what each legacy copy DECLARES, but not
    # whether that declaration is still on disk - a script can declare a log
    # that was never written while the map counts it as owned. One read-only
    # audit resolves every literal to EXISTS or ABSENT and every template to
    # a family count, and a script with nothing resolvable reads STALE.
    # (AC-EOA1..AC-EOA6 pinned in state/queue/tech.md as the R2296 seed row
    # BEFORE the code existed.)
    ("os-evidence-output-audit",
     os.path.join("..", "os", "test_evidence_output_audit.py"), 6),
    # R2323: evidence_variants reads an ORPHAN leg the same whether that round
    # produced a usable trace under a variant name or never produced a trace at
    # all, so the operator opens both legs by hand to learn whether the round
    # is recoverable by a rename. One read-only resolver reads the RUNNER and
    # VERDICT lines inside each orphan round's own legs: TRACE-EXISTS names
    # every runner-carrying leg with its verdict and digest plus the first in
    # name order as the standing-in leg, NO-TRACE names the round when none
    # does, and an undecodable leg refuses the reading.
    # (AC-OTR1..AC-OTR6 pinned in state/queue/tech.md as the R2302 seed row
    # BEFORE the code existed.)
    ("os-orphan-trace",
     os.path.join("..", "os", "test_orphan_trace.py"), 6),
    # R2339: the orphan trace stops being a dead end. orphan_trace names the
    # standing-in leg of an ORPHAN round; this writer PLANS and then performs
    # the promotion of that round to its canonical name, asking orphan_trace
    # for the round, its legs and its standing-in leg rather than re-deriving
    # them. A standings-only pick prefers the first RUNNER PASS leg in name
    # order and names every other green leg, a named non-green source refuses
    # naming the green legs, NO-TRACE and an existing canonical target each
    # refuse with their own code before any byte is written, the dry run is
    # the default, and an executed promotion COPIES one leg so the variant
    # survives its own promotion with the source proved byte-identical.
    # (AC-OTP1..AC-OTP6 pinned in state/queue/tech.md as the R2323 seed row
    # BEFORE the code existed.)
    ("os-orphan-promote",
     os.path.join("..", "os", "test_orphan_promote.py"), 6),
    # R2342: the promotion finally has a record. orphan_promote can now create
    # a canonical evidence name out of a stranded leg, but nothing said which
    # leg it came from, which digest it carried, which round promoted it or
    # until when that judgement holds - so a canonical file no window ever
    # promoted read exactly like one this writer produced. The ledger is read
    # against the live evidence directory and every canonical file lands in
    # exactly one of five disjoint readings (RECORDED, STALE, EXPIRED, MISSING,
    # UNRECORDED) with the two integrity readings outranking expiry; a record
    # whose bytes moved reads STALE naming both digests; an append is raw text
    # with one atomic replace that leaves every neighbour entry byte-identical
    # and refuses a duplicate by naming the recorded entry; and the reader
    # writes nothing, failing closed on an absent declaration.
    # (AC-OPL1..AC-OPL6 pinned in state/queue/tech.md as the R2339 seed row
    # BEFORE the code existed.)
    ("os-orphan-promotion-ledger",
     os.path.join("..", "os", "test_orphan_promotion_ledger.py"), 6),
    # R2356: the promotion writer now asks the ledger before it copies. Until
    # this window orphan_promote's only guard was "does the canonical target
    # exist on disk", so a round the ledger already claimed with no file behind
    # it (a backfilled record, a lapsed judgement) was invisible and a later
    # promotion of the same round could walk over it silently. The gate runs
    # before the writer looks at the target at all: RECORDED, STALE, a LIVE
    # record whose file is gone and an UNRECORDED canonical file each refuse
    # with their own code, while a LAPSED judgement permits the copy and names
    # the until it supersedes. The module holds no write primitive of its own -
    # the only mutation on this path is orphan_promote's single os.replace.
    # (AC-OPW1..AC-OPW6 pinned in state/queue/tech.md as the R2342 seed row
    # BEFORE the code existed.)
    ("os-orphan-promotion-wire",
     os.path.join("..", "os", "test_orphan_promotion_wire.py"), 6),
    # R2343: followup_history names which rounds are unfixed (live at R2343:
    # 413 of 438 read INCOMPLETE) and every one of them reads the same word,
    # while three different debts hide behind it - a legacy log that predates
    # the SECTION ritual and can never carry sections, a log whose sections ran
    # but whose VERDICT line was never written, and a log whose VERDICT exists
    # while a named section is ABSENT. One read-only classifier lands every
    # round in exactly one of four disjoint causes, asking the section
    # vocabulary and the SECTION/VERDICT reading of followup_history rather
    # than restating either, deriving the cause from the log body alone (no
    # clock, no round threshold) and refusing at exit 3 instead of ever
    # reading COMPLETE off a failed read.
    # (AC-FIC1..AC-FIC6 pinned in state/queue/tech.md as the R2325 seed row
    # BEFORE the code existed.)
    ("os-followup-incomplete-cause",
     os.path.join("..", "os", "test_followup_incomplete_cause.py"), 6),
    # R2345: the declarations list read as a HISTORY - the rows come from
    # review_window_decl.shape and the agreement is asked of its resolver, so
    # the two readers cannot disagree about the same file; a rewind refuses
    # naming both rows and rounds and a named move is never a failure.
    # (AC-RWH1..AC-RWH6 pinned in state/queue/tech.md as the R2327 seed row
    # BEFORE the code existed.)
    ("os-review-window-history",
     os.path.join("..", "os", "test_review_window_history.py"), 6),
    # R2346: the acceptance declaration has ONE write path carrying a
    # staleness law - a plan pins the digest it read, an execute re-reads and
    # refuses E_SEG_STALE before a byte is written, and both writers ask the
    # same callable instead of keeping a second copy of the temp-write and
    # replace. (AC-SEG1..AC-SEG6 pinned in state/queue/tech.md as the R2329
    # seed row BEFORE the code existed.)
    ("os-stamp-exempt-guard",
     os.path.join("..", "os", "test_stamp_exempt_guard.py"), 6),
    # R2361: the THIRD writer of the same declaration now asks that guard - the
    # seed generator plans a pinned reading, refuses E_SEG_STALE when another
    # writer moved the file in between, and commits through the one atomic
    # replace instead of one io.open(path, "w"). (AC-SGS1..AC-SGS6 were pinned
    # in state/queue/tech.md:403 as the R2346 seed row BEFORE the code.)
    ("os-stamp-exempt-seed-guard-wire",
     os.path.join("..", "os", "test_stamp_exempt_seed_guard_wire.py"), 6),
    # R2362: the runner finally has an argument guard - reconcile_all has no
    # parser, so any token (--help included) becomes an evidence FILE NAME and
    # starts a real battery. The guard reads CLI_CONTRACT above instead of a
    # second flag list and refuses an unknown flag before any suite starts.
    # (AC-RAG1..AC-RAG6 were pinned in state/queue/tech.md:404 as the R2348
    # seed row BEFORE the code.)
    ("os-runner-arg-guard",
     os.path.join("..", "os", "test_runner_arg_guard.py"), 6),
    # R2363: the declaration finally has a general re-pin writer - the act
    # that was done by a round script with the round and the until window as
    # constants, with no dry run and no refusal surface. The entry set, the
    # status tuple, the judge and the live reading are residue_triage own.
    # (AC-RTRP1..AC-RTRP6 were pinned in state/queue/tech.md:410 as the R2353
    # seed row BEFORE the code.)
    ("os-residue-triage-repin",
     os.path.join("..", "os", "test_residue_triage_repin.py"), 6),
    # R2372: the re-pin composed identical bytes over an already-pinned
    # declaration and still reported PLANNED, so --execute rewrote the same
    # bytes and reported PINNED. The wire adds the NOOP reading, decided by
    # BYTES and never by the head round, returning before the writer is
    # entered, with every non-NOOP path still the shipped writer's own report
    # and codes. (AC-RTRI1..AC-RTRI6 were pinned in state/queue/tech.md:418 as
    # the R2363 seed row BEFORE the code.)
    ("os-residue-triage-repin-idempotent",
     os.path.join("..", "os", "test_residue_triage_repin_idempotent.py"), 6),
    # R2382: the NOOP reading existed in ONE module and not in the tool
    # operators actually run. repin_noop_parity owns the comparison, the
    # shipped CLI imports it, and the parity names the first field the two
    # faces differ on. (AC-RNP1..AC-RNP6 were pinned in state/queue/tech.md:428
    # as the R2372 seed row BEFORE the code.)
    ("os-repin-noop-parity",
     os.path.join("..", "os", "test_repin_noop_parity.py"), 6),
    # R2388: the NOOP comparison was decided by BYTES, which is right about
    # content and wrong about transport - a CRLF declaration carrying the
    # composition read PLANNED and was rewritten. ONE normalisation now owns
    # the EOL dialect and both faces call it at call time. (AC-RNED1..AC-RNED6
    # were pinned in state/queue/tech.md:442 as the R2382 seed row BEFORE the
    # code.)
    ("os-repin-noop-eol-dialect",
     os.path.join("..", "os", "test_repin_noop_eol_dialect.py"), 6),
    # R2389: the NOOP law reached the re-pin path only - the three other
    # declaration writers each composed a fresh document and wrote it through
    # their own atomic replace with no comparison against the bytes already on
    # disk. One shared seam is now asked by all four before any replace.
    # (AC-DWNP1..AC-DWNP6 were pinned in state/queue/tech.md:444 as the R2388
    # seed row BEFORE the code.)
    ("os-declaration-writer-noop-parity",
     os.path.join("..", "os", "test_declaration_writer_noop_parity.py"), 6),
    # R2390: R2383 gave a tool's OWN argument block one renderer, so the
    # shape is owned - but the TABLE it is rendered from is still hand-written
    # beside the parser that accepts the tokens, and nothing compared the two.
    # One reader now derives both sides and names each one-sided flag.
    # (AC-OTPP1..AC-OTPP6 were pinned in state/queue/tech.md:445 as the R2383
    # seed row BEFORE the code; the seeded AC-OTP/E_OTP labels collide with
    # src/os/orphan_promote.py, so free labels were pinned and disclosed.)
    ("os-owner-table-parity",
     os.path.join("..", "os", "test_owner_table_parity.py"), 6),
    # R2391: R2384 read any `.publish(..., EXPORT, ...)` as the proven route
    # without asking WHICH module it resolves to, so a script could hand the
    # export to another publisher and still read CLEAN while never touching
    # the wire that proves the bytes. One reading now resolves the callee
    # through the file's own import lines.
    # (AC-EPWI1..AC-EPWI6 were pinned in state/queue/tech.md:447 as the R2384
    # seed row BEFORE the code.)
    ("os-export-publish-wire-identity",
     os.path.join("..", "os", "test_export_publish_wire_identity.py"), 6),
    # R2400: the routed-publish law was the guard's attribute call only, so a
    # `from M import publish` followed by a bare publish() call read
    # NO-PUBLISH and a current publisher was reported as publishing nothing.
    # One spelling law now reads attribute, from-import and bare.
    # (AC-EPBW1..AC-EPBW6 were pinned in state/queue/tech.md:463 as the R2391
    # seed row BEFORE the code.)
    ("os-export-publish-from-import-law",
     os.path.join("..", "os", "test_export_publish_from_import_law.py"), 6),
    # R2400: the from-import patterns required a dotted module, so a PACKAGE
    # RELATIVE import survived that law as an unbound bare call. One added
    # notion binds it and names the relative module text it cannot place.
    # (AC-RIPB1..AC-RIPB6 were pinned in state/queue/tech.md:465 as the R2400
    # seed row BEFORE the code.)
    ("os-relative-import-publish-binding",
     os.path.join("..", "os", "test_relative_import_publish_binding.py"), 6),
    # R2415: the relative binding named the relative module text but reads one
    # file on its own, so an in-package publisher stayed RELATIVE. One added
    # notion joins a caller-DECLARED package onto that text and the parent
    # law's own classifier then reads WIRE or FOREIGN; a join that climbs past
    # the declaration refuses naming both sides.
    # (AC-PRPI1..AC-PRPI6 were pinned in state/queue/tech.md:482 as the R2402
    # seed row BEFORE the code.)
    ("os-publish-relative-package-identity",
     os.path.join("..", "os", "test_publish_relative_package_identity.py"), 6),
    # R2418: the matrix section byte-compared a freshly stamped render with the
    # shipped doc, so a doc regenerated in another minute read a mismatch of
    # EQUAL byte length on the one volatile line and every real drift hid
    # behind it. The render is now stamp-aligned to the doc it is compared
    # with, asking suite_matrix.doc_stamp at call time - one stamp law.
    # (AC-MSC1..AC-MSC6 were pinned in state/queue/tech.md:493 as the R2414
    # seed row BEFORE the code.)
    ("os-matrix-stamp-compare",
     os.path.join("..", "os", "test_matrix_stamp_compare.py"), 9),
    # R2420: three shipped tables answer three different alias questions and
    # nothing said which one a reader meant, so `from some_wire import other as
    # publish` read bound in the receiver table and unbound in both
    # publish-name tables. One reading now asks all three at call time and
    # prints them side by side, so a file can never read CLEAN while they
    # disagree.
    # (AC-RIAG1..AC-RIAG6 were pinned in state/queue/tech.md:486 as the R2402
    # seed row BEFORE the code.)
    ("os-relative-import-alias-gate",
     os.path.join("..", "os", "test_relative_import_alias_gate.py"), 6),
    # R2422: the alias gate above reads FROM-imports only, so the house idiom
    # `import M as publish` was outside its scope - measured at R2420 at HEAD,
    # that line bound publish in the receiver table while both publish-name
    # tables answered {} and the gate read mentions_publish=False. The plain
    # gate reads the plain-import tail and prints the same three answers.
    # (AC-PIAG1..AC-PIAG6 were pinned in state/queue/tech.md as the R2420 seed
    # row BEFORE the code.)
    ("os-plain-import-alias-gate",
     os.path.join("..", "os", "test_plain_import_alias_gate.py"), 6),
    # R2424: the alias gate reads the plain-import tail itself, but the
    # receiver table behind it matches only the FIRST module of a comma list,
    # so `import os, some_wire as publish` binds {"os": "os"} and says nothing
    # about the second module. This suite proves the per-part reading that
    # prints the dropped binding beside the whole-statement answer.
    # (AC-PICB1..AC-PICB6 were pinned in state/queue/tech.md line 489 as the
    # R2422 seed row BEFORE the code.)
    ("os-plain-import-comma-binding",
     os.path.join("..", "os", "test_plain_import_comma_binding.py"), 6),
    # R2426: the reading above NAMED the dropped comma part; the receiver
    # table itself still drops it, so callee_of returned module '' and the
    # identity reading reported UNRESOLVED for a publisher a plain alias
    # resolves. This suite proves the wire that asks the shipped splitter and
    # adds only the parts the anchored pattern dropped.
    # (AC-PICBW1..AC-PICBW6 were pinned in state/queue/tech.md line 490 as the
    # R2424 seed row BEFORE the code.)
    ("os-comma-binding-wire",
     os.path.join("..", "os", "test_comma_binding_wire.py"), 6),
    # R2428: the wire above RESOLVED a comma-list publisher but no shipped
    # reading asked it, so the identity face still answered UNRESOLVED for the
    # house spelling. This suite proves the consumer that puts the comma-aware
    # table on that path while every file without a comma list keeps its rows.
    # (AC-PICBC1..AC-PICBC6 were pinned in state/queue/tech.md line 491 as the
    # R2426 seed row BEFORE the code.)
    ("os-comma-binding-consumer-wire",
     os.path.join("..", "os", "test_comma_binding_consumer_wire.py"), 6),
    # R2430: the comma-aware table reached the identity face alone, so the
    # two sibling faces still read UNRESOLVED for a comma-list publisher
    # the identity face read as WIRE. One seam now chooses the table for
    # every face. (AC-PICBS1..AC-PICBS6 were pinned in
    # state/queue/tech.md line 492 as the R2428 seed BEFORE the code.)
    ("os-comma-binding-sibling-faces",
     os.path.join("..", "os", "test_comma_binding_sibling_faces.py"), 6),
    # R2432: the pile measurement walked the root and its ONE-LEVEL
    # subdirectories only, so a log filed at qa/rounds/<name> read
    # E_BEPR_NOT_FOUND on every shipped face while it sat on disk. One
    # DECLARED depth is now asked at call time, and a name whose absence
    # cannot be proved refuses naming the depth searched.
    # (AC-BEDP1..AC-BEDP6 were pinned in state/queue/tech.md:494 as the
    # R2404 seed row BEFORE the code.)
    ("os-bare-evidence-deep-pile",
     os.path.join("..", "os", "test_bare_evidence_deep_pile.py"), 6),
    # R2434: the declaration sweep split DECLARATION from GENERAL honestly and
    # then said nothing about GENERAL, so the writers that land a structured
    # document the house keeps (the debt register, src/os/state.json, the
    # residue declaration) chose their own transport. The tier is now read off
    # each writer own os.replace destination and routed through the shared
    # payload derivation at call time. (AC-GWDA1..AC-GWDA6 were pinned in
    # state/queue/tech.md line 498 as the R2409 seed BEFORE the code.)
    ("os-general-writer-dialect-audit",
     os.path.join("..", "os", "test_general_writer_dialect_audit.py"), 6),
    # R2448: a GENERAL writer that RECEIVES its destination as a function
    # parameter read E_GWDA_UNRESOLVED and hid among the unread rows. The
    # destination is now resolved through the module own call sites, with each
    # argument handed back to the audit own resolver. (AC-PDR1..AC-PDR6 were
    # pinned in state/queue/tech.md line 514 as the R2434 seed BEFORE the code.)
    ("os-parameter-destination-resolution",
     os.path.join("..", "os", "test_parameter_destination_resolution.py"), 6),
    # R2821: the CEO three-line face read PASS while its own state_bytes said
    # 65089 against a real 81159 and its top-level current led with R2814
    # against a live R2820, because check() graded two of three synonym fields
    # and never compared a derived count to its source. The unmaintained
    # results block was also 89 percent of a 372300-byte file. (AC-SXF6..AC-SXF10
    # were pinned in src/os/backlog.md BEFORE the code; AC-SXF10 is this row.)
    # R2824: two of the three law rows existed TWICE with different values and
    # neither copy was graded, because apply() only wrote the ceo_face copies and
    # check() graded do/current only. Both copies must now equal the derivation,
    # a strict prefix reddens as a fragment, and one milestone_text() serves the
    # writer and the grader (AC-SXF14..AC-SXF16, pinned BEFORE the code).
    # R2835 adds AC-SXF17/18: the expected round is the newest HEADLINE's label,
    # not the largest number a sentence happens to carry, while the mention
    # fallback survives for a window that wrote no headline at all (16 -> 18).
    # R2969: the round a sentence is published FOR must be the round its own
    # headline labels - a lower-round row that merely mentions the newest round
    # had been published as that round's narrative, so a healthy closeout wrote
    # the old sentence and read stale against its own gate (18 -> 20).
    # R3118: the two ungraded write points in this tool - the apply landing that
    # refused AFTER its own io.open, and the archive rewrite that judged nothing
    # while no production vehicle called it - now share one stage-then-prove
    # door, and the zero-caller fact is asserted (20 -> 22). R3222 gave the
    # ledger counts a real consumer on the export face (22 -> 25). R3224 gave
    # the same face the ledger's existence, so "no ledger" and "empty ledger"
    # stopped publishing the identical block (25 -> 26). R3228 published the
    # census reading there too, as a JSON block that the census itself cannot
    # count (26 -> 29). R3229 widened that block to the whole census - claimed,
    # captured and uncaptured beside the three it already published - so the
    # face carries the denominator and the conservation a reader can check
    # (29 -> 32).
    # R3360: AC-SXFB38 gives this face the three rows it never graded - the two
    # self_drive counts and the results tick row - through one pure reader wired
    # to the shipped recount (38 -> 39).
    # R3383: AC-SXFB39..42 take the census over the document it lands in - the
    # writer and the verifier now ask the same text, a negative control proves
    # the stale block reddens by name, --check stays read-only and idempotent,
    # and a document that will not settle is refused before it lands (39 -> 45).
    # R3520: AC-SXFB41 grades ceo_face.board_pages_skipped against the same
    # derivation that names latest_artifact, and --apply publishes it, so the
    # row the workaround writer owned is shared instead of skipped (45 -> 46).
    ("os-status-export-fresh",
     os.path.join("..", "os", "test_status_export_fresh.py"), 46),
    # R2450: three writers land the CEO-visible export and none of them asked
    # the shared payload derivation, so the document was rewritten in whichever
    # transport the running writer felt like. Every writer the audit derives
    # for that document now asks the law at its own write site, and both
    # transports are proved with a REAL writer call. (AC-SEWD1..AC-SEWD6 were
    # pinned in state/queue/tech.md:516 as the R2448 seed BEFORE the code.)
    ("os-status-export-writer-dialect-wire",
     os.path.join("..", "os", "test_status_export_writer_dialect_wire.py"), 6),
    # R2452: the R2450 dialect wire proved both transports for the QUEUE-FLOOR
    # writer only, while three writers land docs/status-export.json. This suite
    # asks every derived writer for both transports in its own publishable
    # world and publishes a refusal as UNPROVABLE with the writer own code
    # rather than dropping it. (AC-SEWS1..AC-SEWS6 were pinned in
    # state/queue/tech.md:518 as the R2450 seed BEFORE the code.)
    ("os-status-export-writer-transport-scope",
     os.path.join("..", "os", "test_status_export_writer_transport_scope.py"), 6),
    # R2393: the ledger law was LEDGER_PREFIX_RE = ^R(\d{3,5}) tokens: and
    # nothing asked it BEFORE a line was appended, so the R2392 closeout
    # wrote a date-prefixed ledger line and four suites went red a window
    # later. One door now asks the law at the write path.
    # (AC-LLSG1..AC-LLSG6 were pinned in state/queue/tech.md:470 as the
    # R2393 seed row BEFORE the code.)
    ("os-ledger-line-shape-guard",
     os.path.join("..", "os", "test_ledger_line_shape_guard.py"), 6),
    # R2832: the export window hangs on the max ^YYYY-MM-DD prefix of the
    # live log, and the only thing that asked that shape was a ValueError
    # raised at READ time - so it detected by crashing, and three queue-face
    # suites went red on a traceback instead of a verdict (R2831 measured
    # 14 live lines, none anchored). The law is now a library function with
    # its own gate, and an unanchored log fails as E_EC_NO_DATE_ANCHOR.
    # (AC-RMS1..AC-RMS6 were pinned in the R2832 row of src/os/backlog.md
    # BEFORE this code.)
    ("os-ledger-round-main-shape",
     os.path.join("..", "os", "test_ledger_round_main_shape.py"), 9),
    # R2597: the R2596 closeout appended 'tokens: local=...' with no round
    # label, so seven ledger suites read that round as having no ledger line.
    # The write path still has no door asking the law, so the repair face is
    # shipped with its proof instead of a hand edit. (AC-RTP1..AC-RTP6 were
    # stated in the module docstring BEFORE this file existed and are the
    # R2597 verification window's birth-site repair.)
    ("os-ledger-tokens-prefix-repair",
     os.path.join("..", "os", "test_repair_tokens_prefix.py"), 8),
    # R2383: the imported runner contract had one owner after R2373, but a
    # tool's OWN argument block still had none - the guard wrote a literal
    # and the help wire composed its own flag line. One renderer owns that
    # shape now. (AC-OUB1..AC-OUB6 were pinned in state/queue/tech.md:429
    # as the R2373 seed row BEFORE the code.)
    ("os-own-usage-block-renderer",
     os.path.join("..", "os", "test_own_usage_block_renderer.py"), 6),
    # R2373: the runner contract had TWO formatters - the guard's two-line
    # usage block and the help wire's one-line house line - so a third tool
    # would have made three. contract_usage_renderer now owns the vocabulary
    # (the required keys, the flag spelling and the honest "(none)") and both
    # CLIs ask it, while every already-published line stays byte-identical.
    # (AC-CUR1..AC-CUR6 were pinned in state/queue/tech.md:419 as the R2366
    # seed row BEFORE the code.)
    ("os-contract-usage-renderer",
     os.path.join("..", "os", "test_contract_usage_renderer.py"), 6),
    # R2374: queue_floor_reading_wire had exactly one published reading and
    # docs/status-export.json carried no queue line at all, so the corrected
    # number had no consumer on the face the reader opens.
    # (AC-QFE1..AC-QFE6 were pinned in state/queue/tech.md:420 as the R2368
    # seed row BEFORE the code.)
    ("os-queue-floor-export-face",
     os.path.join("..", "os", "test_queue_floor_export_face.py"), 6),
    # R2375: R2374 gave docs/status-export.json a queue section derived at
    # write time, but nothing watched it - check_export_consistency opens only
    # the twelve self_drive fields, so the block could age silently after a
    # queue edit. (AC-QEF1..AC-QEF6 were pinned in state/queue/tech.md:421 as
    # the R2374 seed row BEFORE the code.)
    ("os-queue-export-freshness-gate",
     os.path.join("..", "os", "test_queue_export_freshness_gate.py"), 6),
    # R2376: R2375 shipped a gate that can NAME a stale queue block, but only
    # a human typing the CLI ever ran it - the writer replaced the export with
    # whatever section it had just composed, unproven. (AC-QEG1..AC-QEG6 were
    # pinned in state/queue/tech.md:422 as the R2375 seed row BEFORE the code.)
    ("os-queue-export-gate-wire",
     os.path.join("..", "os", "test_queue_export_gate_wire.py"), 6),
    # R2497: the round export driver re-derived the CEO-visible queue block out
    # of queue_floor while the published section is queue_floor_export_face's
    # DISCOUNTED reading, so a freshly refreshed export could carry a stale
    # block and R2452/R2453 both had to land it by hand. (AC-EDQF1..AC-EDQF6
    # were pinned in state/queue/tech.md:531 as the R2453 seed row BEFORE the
    # code.)
    ("os-export-driver-queue-face",
     os.path.join("..", "os", "test_export_driver_queue_face.py"), 6),
    # R2498: check_export_consistency is the twenty-one-check face every window
    # trusts and it never opens the export's queue block - R2497 MEASURED a
    # doctored export reading pass=21 fail=0 while queue_export_freshness_gate
    # read STALE on the same document. (AC-ECQF1..AC-ECQF6 were pinned in
    # state/queue/tech.md:533 as the R2497 seed row BEFORE the code; AC-ECQF7
    # came with the R3361 board head: a named root is graded, not skipped.)
    ("os-export-consistency-queue-face",
     os.path.join("..", "os", "test_export_consistency_queue_face.py"), 7),
    # R2501: the closeout parity wire lands either transport but trusts the text
    # its caller hands in - a composition made from document A published over
    # document B read WRITTEN/AGREES and wrote A's content into B (measured at
    # R2454). One face now binds the handed text to the target's own shipped
    # composition at CALL time and refuses, naming the first differing field
    # from the shipped difference law, before any byte is staged.
    # (AC-CEPM1..AC-CEPM6 were pinned in state/queue/tech.md:535 as the R2454
    # seed row BEFORE the code.)
    ("os-closeout-export-parity-text-binding",
     os.path.join("..", "os", "test_closeout_export_parity_text_binding.py"), 6),
    # R2377: R2376 gave the export a proved write path, but the closeout that
    # publishes every round still calls QFE.apply and writes the document
    # itself, so the wire had no caller in the real path and two writers
    # published one face with nothing measuring agreement. (AC-ECGP1..AC-ECGP6
    # were pinned in state/queue/tech.md:423 as the R2376 seed row BEFORE the
    # code.)
    ("os-export-closeout-gate-parity",
     os.path.join("..", "os", "test_export_closeout_gate_parity.py"), 6),
    # R2378: R2377 shipped the parity as a CLI with no caller, so a closeout
    # could still publish a queue block nobody proved. This wire is the caller:
    # it stages the bytes it is about to publish, asks the parity over that
    # staged document, and only replaces the export on AGREES. (AC-CEPW1..
    # AC-CEPW6 were pinned in state/queue/tech.md:424 as the R2377 seed row
    # BEFORE the code.)
    ("os-closeout-export-parity-wire",
     os.path.join("..", "os", "test_closeout_export_parity_wire.py"), 16),
    # R2454: MEASURED at R2452 the closeout wire could not publish a CRLF
    # export at all - the parity composed LF text while the gate wire kept the
    # target dialect, so the refusal was transport-only, not content drift. The
    # composition now lands the target's own transport, asked of the shipped
    # dialect law at CALL time, and this wire publishes and reads back what it
    # landed. (AC-CEPD1..AC-CEPD6 were pinned in state/queue/tech.md:520 as the
    # R2452 seed row BEFORE the code.)
    ("os-closeout-export-parity-dialect-wire",
     os.path.join("..", "os", "test_closeout_export_parity_dialect_wire.py"), 20),
    # R2379: the batch writer refused a status that disagreed with the live
    # reading, but nothing told the operator WHAT that status was, so a --pair
    # list cost a refused call to compose. This face names every residue round
    # with its live status (stamp_residue's own read, reached through
    # residue_triage) and reads NOT-RESIDUE for a round outside it, and the
    # batch CLI's --check now asks it. (AC-RSBF1..AC-RSBF6 were pinned in
    # state/queue/tech.md:425 as the R2369 seed row BEFORE the code.)
    ("os-residue-batch-status-face",
     os.path.join("..", "os", "test_residue_batch_status_face.py"), 6),
    # R2384: R2378 routed one closeout through the parity wire, but the export
    # has three writers and only one asked it, so the bypass was a habit rather
    # than a measurement. export_publish_path_guard reads every script in a tree
    # and names each one that writes the export itself, while a script that
    # publishes through the wire reads CLEAN - a property of the code, not a
    # blessed filename. (AC-EPPG1..AC-EPPG6 were pinned in state/queue/tech.md:431
    # as the R2378 seed row BEFORE the code.)
    ("os-export-publish-path-guard",
     os.path.join("..", "os", "test_export_publish_path_guard.py"), 6),
    # R2385: the batch writer names the live status of every residue round, but
    # the SINGLE writer printed none, so composing one --append cost exactly the
    # refused call the batch CLI no longer costs. Its --check now asks one face
    # that answers the asked round WITH its live status, and a round outside the
    # residue reads NOT-RESIDUE with its own code. (AC-SASF1..AC-SASF6 were
    # pinned in state/queue/tech.md:433 as the R2379 seed row BEFORE the code.)
    ("os-single-append-status-face",
     os.path.join("..", "os", "test_single_append_status_face.py"), 6),
    # R2386: the guarded pile follows the evidence path, but a BARE filename
    # has no directory part and fell back to a constant, so the guard could
    # once more speak about a pile the file does not belong to. The pile is
    # now MEASURED under the root, and a name that lives nowhere (or in two
    # piles) refuses with its own code instead of reading a default.
    # (AC-BEPR1..AC-BEPR6 were pinned in state/queue/tech.md:434 as the R2380
    # seed row BEFORE the code.)
    ("os-bare-evidence-pile-refusal",
     os.path.join("..", "os", "test_bare_evidence_pile_refusal.py"), 6),
    # R2396: the matrix section guarded the pile a bare evidence name was
    # MEASURED to live in, but still handed the ORIGINAL string to the tool -
    # which resolves it against the root, so the guard could speak about one
    # pile while the rendered doc came from another. The tool argument is now
    # derived from that same measured pile, a name carrying a directory is
    # handed through byte for byte, and a name that cannot be placed refuses
    # before the tool is called at all. (AC-MEPC1..AC-MEPC6 were pinned in
    # state/queue/tech.md:454 as the R2386 seed row BEFORE the code.)
    ("os-matrix-evidence-pile-consistency",
     os.path.join("..", "os", "test_matrix_evidence_pile_consistency.py"), 6),
    # R2404: the matrix section already handed its tool the measured pile, but
    # the follow-up CLI still joined a bare evidence name to the root and
    # answered MISSING EVIDENCE - the only face an operator walks disagreed
    # with the face that guarded the pile. (AC-FBEF1..AC-FBEF6 were pinned in
    # state/queue/tech.md:476 as the R2396 seed row BEFORE the code.)
    ("os-followup-bare-evidence-face",
     os.path.join("..", "os", "test_followup_bare_evidence_face.py"), 6),
    # R2387: the review-window parity compares two rewind booleans, so it
    # reads PARITY-AGREES when NEITHER face could read the declaration - a
    # green over exactly the file that would break both paths. This face names
    # the ignorance (PARITY-UNKNOWN, exit 1) and keeps every informed reading
    # byte for byte. (AC-RWGB1..AC-RWGB6 were pinned in state/queue/tech.md:439
    # as the R2381 seed row BEFORE the code.)
    ("os-review-window-guard-parity-blind-agreement",
     os.path.join("..", "os",
                  "test_review_window_guard_parity_blind_agreement.py"), 6),
    # R2397: the acting path asks the blind-agreement reading, so a split and
    # a blind green refuse where entries would be aged.
    ("os-review-window-guard-parity-consumer-wire",
     os.path.join("..", "os",
                  "test_review_window_guard_parity_consumer_wire.py"), 6),
    # R2398: a writer that actually changes a declaration keeps that
    # declaration's own line endings instead of converting every line to LF.
    ("os-declaration-writer-dialect-preservation",
     os.path.join("..", "os",
                  "test_declaration_writer_dialect_preservation.py"), 6),
    # R2399: a constant is an own-flag table only when a help or usage path in
    # the same file reads it, so the three measured data-constant false
    # positives stop while runner_arg_guard's real drift stays.
    ("os-owner-table-usage-wire",
     os.path.join("..", "os", "test_owner_table_usage_wire.py"), 6),
    # R2406: R2398 closed the transport for the four SPLICE writers and left
    # the RE-RENDER out, so a re-pin of a CRLF declaration still converted
    # every line to LF. The re-pin now asks the shipped writer law for the
    # payload at call time, keeps an LF declaration byte-identical and refuses
    # a MIXED one before any byte. (AC-RDPL1..AC-RDPL6 were pinned in
    # state/queue/tech.md:478 as the R2398 seed row BEFORE the code.)
    ("os-repin-dialect-preservation",
     os.path.join("..", "os", "test_repin_dialect_preservation.py"), 6),
    # every LIBRARY writer of a JSON declaration asks the one dialect law.
    # (AC-LDWS1..AC-LDWS6 were pinned in state/queue/tech.md:479 as the
    # R2406 seed row BEFORE the code.)
    ("os-library-declaration-dialect-sweep",
     os.path.join("..", "os", "test_library_declaration_dialect_sweep.py"), 6),
    # R2412: the two shipped table readers answer two different questions,
    # so both are asked of the same file and every disagreement is
    # published with its reason instead of being inferred from two logs.
    # (AC-OTRP1..AC-OTRP6 were pinned in state/queue/tech.md:480 as the
    # R2399 seed row BEFORE the code.)
    ("os-owner-table-reader-parity",
     os.path.join("..", "os", "test_owner_table_reader_parity.py"), 6),

    # R2436: the split face publishes the disagreement every round, but there
    # was no way to say a known law false positive was reviewed and accepted,
    # so the debt count could never reach zero. The triage declaration moves a
    # reviewed row out of the split while still printing both verdicts, and
    # ages an entry whose row is gone into STALE. (AC-OTST1..AC-OTST6 were
    # pinned in state/queue/tech.md:500 as the R2412 seed row BEFORE the code.)
    ("os-owner-table-split-triage",
     os.path.join("..", "os", "test_owner_table_split_triage.py"), 6),
    # R2438: the triage declaration records since_round on every acceptance
    # but nothing aged it, so an acceptance written at R2436 and one accepted
    # a year earlier read identically - a never-expiring waiver. One face now
    # measures the age against the supplied round and prints AGED while the
    # row stays TRIAGED until re-reviewed. (AC-OTTE1..AC-OTTE6 were pinned in
    # state/queue/tech.md:502 as the R2436 seed row BEFORE the code.)
    # R3161 added AC-OTTE7: the window is per entry when the declaration
    # carries one, falling back to the global default (6 -> 7 criteria).
    ("os-owner-table-triage-expiry",
     os.path.join("..", "os", "test_owner_table_triage_expiry.py"), 7),
    # R2440: a package-relative publish joined onto its DECLARED package was
    # never checked against the modules the read tree carries, so a typo read
    # FOREIGN exactly like a genuinely foreign wire (measured at R2415). The
    # corpus is measured off the tree's own .py files and a join with nothing
    # behind it reads MISSING-MODULE, while a join with a file behind it and a
    # run with no package keep the parent's reading. (AC-RMEF1..AC-RMEF6 were
    # pinned in state/queue/tech.md:504 as the R2415 seed row BEFORE the code.)
    ("os-relative-module-existence-face",
     os.path.join("..", "os", "test_relative_module_existence_face.py"), 6),
    # R2491: the existence face measures its corpus by walking the root it is
    # given, so a join whose module lives OUTSIDE that root (an installed
    # package, or a publisher in a subdirectory while the package sits at the
    # tree top) read MISSING-MODULE exactly like a broken import. Every absence
    # now carries the scope it was judged against - the root as given and the
    # corpus size - and caller-declared extra names are merged on top of the
    # measured tree instead of replacing it. (AC-RMSC1..AC-RMSC6 pinned in
    # state/queue/tech.md:525 as the R2440 seed row BEFORE the code.)
    ("os-relative-module-corpus-scope",
     os.path.join("..", "os", "test_relative_module_corpus_scope.py"), 6),
    # R2492: the corpus scope face measures the tree root-wide, but nothing
    # asked whether the DECLARED package is carried by it, so --package
    # nosuchpkg joined every relative import onto a package that does not
    # exist and published a declaration typo as N broken imports. A
    # declaration with no module at or under it now refuses ONCE as
    # E_RMPP_NO_PACKAGE, naming the declaration and the corpus searched, and
    # no per-import MISSING-MODULE row is invented. A carried package keeps
    # the parent reading byte for byte. (AC-RMPP1..AC-RMPP6 pinned in
    # state/queue/tech.md as the R2440 seed row BEFORE the code.)
    ("os-relative-package-presence-refusal",
     os.path.join("..", "os", "test_relative_package_presence_refusal.py"), 6),
    # R2442: --stamp-from let a render follow another document's stamp but the
    # artifact could not say so - the command line named only --evidence, so a
    # borrowed-stamp render was byte-for-byte identical to an ordinary one
    # (measured at R2418). One src/os law now writes the borrow into the
    # artifact and reads it back for --check, with the label owned by
    # suite_matrix_patterns.json. (AC-MSPL1..AC-MSPL6 were pinned in
    # state/queue/tech.md:508 as the R2418 seed row BEFORE the code.)
    ("os-matrix-stamp-provenance-line",
     os.path.join("..", "os", "test_matrix_stamp_provenance_line.py"), 6),
    # R2494: the provenance line names the document a stamp was borrowed from
    # but nothing asked whether that document still EXISTS, so a dangling
    # borrow read exactly like a live one. (AC-MSFL1..AC-MSFL6 were pinned in
    # state/queue/tech.md:529 as the R2442 seed row BEFORE the code.)
    ("os-matrix-stamp-from-liveness",
     os.path.join("..", "os", "test_matrix_stamp_from_liveness.py"), 6),
    # R2444: the sibling reading (R2430) compared the from-import face with
    # the relative face only, while the identity face reaches the comma-aware
    # table by a DIFFERENT seam (comma_binding_consumer_wire). All three faces
    # are now asked over one tree and each disagreement is published with the
    # seam that actually fired. (AC-PICIC1..AC-PICIC6 were pinned in
    # state/queue/tech.md:510 as the R2430 seed row BEFORE the code.)
    ("os-comma-binding-identity-face-compare",
     os.path.join("..", "os", "test_comma_binding_identity_face_compare.py"), 6),
    # R2446: the R2444 compare reads each face VERDICT and publisher SET, so a
    # per-line disagreement under an agreeing verdict was invisible (measured
    # at R2444: one identity detail row rewritten still reads FACES-AGREE
    # rc=0 differences=0). The keys the faces DO share are now compared per
    # (path, line) and a face that publishes nothing on a line the others
    # publish is named SILENT rather than counted as agreement.
    # (AC-PFRD1..AC-PFRD6 were pinned in state/queue/tech.md:512 as the R2444
    # seed row BEFORE the code.)
    ("os-comma-binding-face-row-drift",
     os.path.join("..", "os", "test_comma_binding_face_row_drift.py"), 6),
    # R2486: the row-drift reading compares only the keys EVERY face carries,
    # so MEASURED at R2446 the intersection was module/receiver/state/text and
    # `kind` (from-import + relative, 22 rows over 11 files) and `relative`
    # (relative only, 11 rows) were dropped in silence. Every published key is
    # now read across the faces that actually carry it: a two-of-three
    # disagreement is ROWS-SPLIT naming both carriers and a one-of-three key is
    # SINGLE-FACE with its carrier count instead of silence.
    # (AC-PFKC1..AC-PFKC6 were pinned in state/queue/tech.md:522 as the R2446
    # seed row BEFORE the code.)
    ("os-row-key-carrier-scope",
     os.path.join("..", "os", "test_row_key_carrier_scope.py"), 6),
    # R2502 patterns label readability face: a label is asked whether it is
    # readable text at CALL time - a broken codepoint, or a script no sibling
    # label in the same file carries, is SUSPECT with the exact codepoints
    # named, and a suspect label refuses publication while a clean file
    # reaches the renderer untouched. Derived from unicodedata per codepoint,
    # never from a key list or a blessed-script table; the patterns file is
    # never rewritten. (AC-PLR1..AC-PLR6 were pinned in state/queue/tech.md:538
    # as the R2494 seed row BEFORE the code.)
    ("os-patterns-label-readability",
     os.path.join("..", "os", "test_patterns_label_readability.py"), 6),
    # R2503 render-path consumer of that gate: the R2502 face protected only
    # callers that chose publish(), while the shipped generator read the
    # patterns file with json.load and interpolated every label into the
    # artifact. The render path now asks the same ONE gate at CALL time and
    # refuses at exit 4 naming its code and the label key with no artifact
    # byte written, while a clean file still renders byte-identically.
    # (AC-PLRC1..AC-PLRC6 were pinned in state/queue/tech.md:540 at R2502
    # BEFORE the code.)
    ("os-patterns-label-readability-render-consumer",
     os.path.join("..", "os",
                  "test_patterns_label_readability_render_consumer.py"), 6),
    # R2505 (AC-PNLT1..AC-PNLT6, criteria pinned in state/queue/tech.md:542 at
    # R2503 BEFORE the code): both gates above read patterns["labels"] only,
    # while render interpolates header_note, response_text, every caption and
    # every face label - a doctored header_note carrying U+FFFD read
    # publishable=True and the composed artifact really carried it. The render
    # now asks ONE reading, derived from what the render actually reads, over
    # the same shipped per-codepoint law, and refuses at exit 4 naming the
    # FIELD with no artifact byte written.
    ("os-patterns-non-label-text-readability",
     os.path.join("..", "os",
                  "test_patterns_non_label_text_readability.py"), 6),
    # R2507 (AC-ADTR1..AC-ADTR6, criteria pinned in state/queue/tech.md as
    # the R2507 claim row BEFORE the code): both gates above read the
    # PATTERNS DOCUMENT, while render also interpolates the registry labels
    # and paths and every string billable_faces reads out of each product
    # config.json - a registry label carrying U+FFFD rendered straight into
    # the CEO-visible artifact while the shipped gate read publishable=True.
    # The render now asks ONE reading over that disk-sourced set, derived
    # from what the render actually reads, through the same shipped
    # per-codepoint law, and refuses at exit 4 naming the SOURCE and the
    # field with no artifact byte written.
    ("os-artifact-disk-text-readability",
     os.path.join("..", "os",
                  "test_artifact_disk_text_readability.py"), 6),
    # R2509 (AC-EVNM1..AC-EVNM6, criteria pinned in state/queue/tech.md:547 at
    # R2507 BEFORE the code): the disk-text reading above derives what the
    # render reads off DISK, but its coverage probe hands the render a CONSTANT
    # evidence path, so the evidence file NAME the artifact prints sits outside
    # that set - a copy of the real evidence named with U+FFFD rendered into
    # the document while the shipped reading still read publishable=True. The
    # render now asks ONE reading over the strings it really takes from the
    # evidence path, through the same shipped per-codepoint law, and refuses at
    # exit 4 naming the PIECE and the NAME with no artifact byte written.
    ("os-evidence-name-text-coverage",
     os.path.join("..", "os",
                  "test_evidence_name_text_coverage.py"), 6),
    # R2511 claim, AC-STPT1..AC-STPT6 (pinned in state/queue/tech.md:549 at
    # R2509 BEFORE the code): the two CALLER-SUPPLIED strings the render prints
    # - the generation stamp and the --stamp-from provenance source - were
    # covered by no shipped reading, so a broken codepoint in either reached
    # the CEO-visible artifact while every existing gate read publishable=True.
    # render now asks ONE reading over what it actually prints from those two
    # values, through the same shipped per-codepoint law, and refuses at exit 4
    # naming the PIECE and the VALUE with no artifact byte written.
    ("os-stamp-text-coverage",
     os.path.join("..", "os",
                  "test_stamp_text_coverage.py"), 6),
    # R2513 claim, AC-PSMR1..AC-PSMR6 (pinned in state/queue/tech.md:551 at
    # R2511 BEFORE the code): wiring the fifth guard seam into render cost two
    # hand edits to probes that had already shipped, because every probe
    # enumerated the seam names it quieted. ONE reading now derives the seam
    # set from the shipped render at CALL time and names every probe that has
    # fallen behind (MISSING-SEAM with the seam and the file) instead of
    # running it, so a probe cannot silently fall behind the render again.
    ("os-probe-seam-registry",
     os.path.join("..", "os",
                  "test_probe_seam_registry.py"), 6),
    # R2870 claim, AC-PSFM1..AC-PSFM6 (pinned in state/queue/tech.md at
    # R2870 BEFORE the code): the fan-out map shipped at R2867 without a
    # suite of its own, so its own law was unguarded - a miscount, a cycle
    # that recursed instead of refusing, or a write smuggled into a
    # read-only tool would have been read by a human or by nobody. Six
    # criteria pin the two shapes it must distinguish (CALLS 2 and CALLS 1),
    # the cycle refusal (depth -1), the live partition, the pure-read CLI
    # and the source hygiene.
    ("os-probe-seam-fanout-map",
     os.path.join("..", "os",
                  "test_probe_seam_fanout_map.py"), 6),
    # R2515 claim, AC-PSF1..AC-PSF6 (pinned in state/queue/tech.md:552 at
    # R2513 BEFORE the code): MEASURED at R2513 that a probe forwarding its
    # seam quieting through a shared helper names no seam itself, so the
    # registry read it OUT-OF-SCOPE while the helper read COVERED. ONE reading
    # now follows the quieting one hop through the modules the probe imports
    # at call time, so a forwarding probe is answered on its own row
    # (COVERED or MISSING-SEAM naming the seam and the file) and is never run.
    ("os-probe-seam-forwarding-scope",
     os.path.join("..", "os",
                  "test_probe_seam_forwarding_scope.py"), 6),
    # R2517 claim, AC-PSL1..AC-PSL6 (pinned in state/queue/tech.md:553 at
    # R2515 BEFORE the code): MEASURED at R2515 that a probe importing its
    # quieting helper INSIDE a function body reads OUT-OF-SCOPE, because the
    # forwarding face follows only module-level imports, so a lazy forwarding
    # probe was invisible again. ONE reading now follows function-level
    # imports too on the same cycle-guarded same-root walk, so a lazy
    # forwarding probe is answered on its own row (COVERED or MISSING-SEAM
    # naming the seam and the file) and is never run.
    ("os-probe-seam-lazy-scope",
     os.path.join("..", "os",
                  "test_probe_seam_lazy_scope.py"), 6),
    # R2519 claim, AC-PDI1..AC-PDI6 (pinned in state/queue/tech.md:555 at
    # R2517 BEFORE the code): MEASURED at R2517 that a probe building its
    # import at RUN time reads OUT-OF-SCOPE, because every reader below it
    # resolves import STATEMENTS off a syntax tree. ONE reading now follows a
    # computed import whose module name is a string constant visible in the
    # probe own tree (importlib.import_module, __import__, a from-import of
    # import_module, a module-level binding of the callable) on the same
    # cycle-guarded same-root walk, so such a probe is answered on its own row
    # (COVERED or MISSING-SEAM naming the seam and the file) and is never run;
    # a name that is not a constant is named as unresolved rather than guessed.
    ("os-probe-seam-dynamic-import-scope",
     os.path.join("..", "os",
                  "test_probe_seam_dynamic_import_scope.py"), 6),
    # R2521 AC-PCB1: the seam reading that follows a dynamic module name
    # through the STRING CONSTANT bindings a probe own tree declares (str
    # literal, tuple/list element by constant index, dict value by constant
    # key), so a probe written that way is answered on its own row instead
    # of reading OUT-OF-SCOPE; a name bound to a computation is named and
    # never evaluated (589 -> 590 suites, 4510 -> 4516 criteria).
    ("os-probe-seam-constant-binding-scope",
     os.path.join("..", "os",
                  "test_probe_seam_constant_binding_scope.py"), 6),
    # R2523 AC-PLC1: the seam reading that follows a dynamic module name
    # through string constants declared in the enclosing FUNCTION body and
    # through a constant-key lookup into a module-level container reached by
    # a plain attribute on a module bound in the same root, so a probe
    # written that way is answered on its own row instead of reading
    # OUT-OF-SCOPE; a name built by a call or a comprehension is named and
    # never evaluated (590 -> 591 suites, 4516 -> 4522 criteria).
    ("os-probe-seam-local-constant-scope",
     os.path.join("..", "os",
                  "test_probe_seam_local_constant_scope.py"), 6),
    # R2525 - a probe that declares its module name in an ANNOTATED
    # assignment, a walrus binding or a for-loop target of one str
    # literal reads COVERED instead of OUT-OF-SCOPE, and one more
    # attribute hop on a module-level constant tree is followed when
    # the probe own imports name the module; a name computed at run
    # time is named and never evaluated (591 -> 592 suites, 4522 ->
    # 4528 criteria).
    ("os-probe-seam-annotated-constant-scope",
     os.path.join("..", "os",
                  "test_probe_seam_annotated_constant_scope.py"), 6),
    # R2527 - a constant followed through an ALIAS resolves to the same
    # value with the chain it took published on the row, a with-as
    # binding and a multi-value for target are NAMED instead of reading
    # empty, and a deep dict chain either resolves with its full label
    # or names the hop that broke (592 -> 593 suites, 4528 -> 4534
    # criteria).
    ("os-probe-seam-constant-alias-scope",
     os.path.join("..", "os",
                  "test_probe_seam_constant_alias_scope.py"), 6),
    # R2529 - a for-loop over a NAMED constant, an annotated alias whose
    # value is a subscript or attribute chain, and a container alias whose
    # elements are names resolve through the shipped tables with the chain
    # they took published on the row, while a call, a format, a
    # comprehension and an unresolvable element are NAMED rather than
    # reading empty (593 -> 594 suites, 4534 -> 4540 criteria).
    ("os-probe-seam-alias-expression-scope",
     os.path.join("..", "os",
                  "test_probe_seam_alias_expression_scope.py"), 6),
    # R2531 - a for-loop whose iterable is a NAME, an attribute chain into a
    # same-root module, or a container literal resolves only when it holds
    # EXACTLY ONE element and carries the chain it took; a multi-element
    # container is NAMED ambiguous rather than resolved to its first element,
    # and a call, a format, a comprehension, a string and a broken hop are
    # NAMED rather than reading empty (594 -> 595 suites, 4540 -> 4546).
    ("os-probe-seam-for-container-name",
     os.path.join("..", "os",
                  "test_probe_seam_for_container_name.py"), 6),
    # R2533 - a for-loop whose iterable is a constant SUBSCRIPT of a container
    # name or of a same-root module chain resolves only when the result holds
    # EXACTLY ONE element and carries the chain WITH its key; a missing or
    # computed key, a broken hop, a two-element result and a call base are
    # NAMED, and a multi-target loop is NAMED instead of being ignored
    # (595 -> 596 suites, 4546 -> 4552 criteria).
    ("os-probe-seam-subscript-container-scope",
     os.path.join("..", "os",
                  "test_probe_seam_subscript_container_scope.py"), 6),
    # R2535 - a for-loop whose iterable is a CHAIN of two or more constant
    # subscripts on a literal container resolves only when the result holds
    # EXACTLY ONE element and carries the chain with EVERY key; a missing key,
    # an integer index into a tuple, a call, a format and a comprehension step
    # are NAMED together with the HOP that broke (596 -> 597 suites,
    # 4552 -> 4558 criteria).
    ("os-probe-seam-nested-subscript-scope",
     os.path.join("..", "os",
                  "test_probe_seam_nested_subscript_scope.py"), 6),
    # R2537 - a for-loop step that is a NAME bound to a string constant
    # resolves at CALL time through the constant tables and carries BOTH the
    # key value and the binding label; an annotated or walrus binding of the
    # same constant resolves too, while a twice-bound name is NAMED ambiguous
    # and a name bound to a call, a format or a comprehension is NAMED at its
    # hop and never evaluated (597 -> 598 suites, 4558 -> 4564 criteria).
    ("os-probe-seam-nested-key-binding-scope",
     os.path.join("..", "os",
                  "test_probe_seam_nested_key_binding_scope.py"), 6),
    # R2539 - a NAME step resolves against the binding table of the SCOPE the
    # loop is in (module body vs the enclosing function), the scope it took is
    # published on the row, a module name reaches a function loop only when
    # that function does not shadow it (a shadow is announced), and a name
    # bound twice INSIDE one scope is still NAMED ambiguous
    # (598 -> 599 suites, 4564 -> 4570 criteria).
    ("os-probe-seam-name-binding-scope-awareness",
     os.path.join("..", "os",
                  "test_probe_seam_name_binding_scope_awareness.py"), 6),
    # R2541 - a NAME step resolves against the bindings that PRECEDE the loop
    # in its scope, a class body is its own scope, a name rebound after the
    # loop resolves to the earlier value with the later write published, and
    # a comprehension loop is NAMED with its kind instead of dropped
    # (599 -> 600 suites, 4570 -> 4576 criteria).
    ("os-probe-seam-name-binding-position-scope",
     os.path.join("..", "os",
                  "test_probe_seam_name_binding_position_scope.py"), 6),
    # R2543 - a NAME step resolves only when its binding is PROVED to run: a
    # binding behind a branch, a loop or a handler is NAMED with its guard, a
    # with-as binding is NAMED with that shape, and two exclusive arms of one
    # branch publish BOTH arms instead of one ambiguity word
    # (600 -> 601 suites, 4576 -> 4582 criteria).
    ("os-probe-seam-name-binding-control-flow-scope",
     os.path.join("..", "os",
                  "test_probe_seam_name_binding_control_flow_scope.py"), 6),
    # R2545 - guards are AGGREGATED rather than the first one named: two arms
    # of one if binding the same literal resolve instead of refusing, two
    # separate guard groups are published as two groups, and every guard on a
    # nested path is published outermost first
    # (601 -> 602 suites, 4582 -> 4588 criteria).
    ("os-probe-seam-name-binding-control-flow-guard-scope",
     os.path.join("..", "os",
                  "test_probe_seam_name_binding_control_flow_guard_scope.py"), 6),
    # R2547 - a binding resolves only when its guard group covers EVERY path
    # and every arm binds the same single literal: an if/elif/else chain, a
    # one-handler try/except with no else and no finally, and a conditional
    # expression whose operands agree; a differing group publishes EVERY arm,
    # and a match statement is collected with its case count but never
    # resolved (602 -> 603 suites, 4588 -> 4594 criteria).
    ("os-probe-seam-name-binding-control-flow-guard-exhaustive",
     os.path.join("..", "os",
                  "test_probe_seam_name_binding_control_flow_guard_exhaustive.py"),
     6),
    # R2549 - a nested guard tree whose EVERY leaf binds the same single
    # literal resolves to it through its ROOT group, an arm that binds nothing
    # is named partial:<arm>, a loop standing on the path is named loop:<line>,
    # and leaves that disagree publish every leaf by its full path; the two
    # shipped answers ride beside it (603 -> 604 suites, 4594 -> 4600
    # criteria).
    ("os-probe-seam-name-binding-nested-exhaustive-path",
     os.path.join("..", "os",
                  "test_probe_seam_name_binding_nested_exhaustive_path.py"),
     6),
    # R2551 - a direct arm binding that AGREES with a nested tree under it
    # resolves to that literal, a direct binding that disagrees publishes both
    # by full path, a try else rebinding the same literal is coverage while an
    # empty else is named partial:else, and a with-as arm is named
    # with-as:<arm>; the nested face answer rides beside it (604 -> 605
    # suites, 4600 -> 4606 criteria).
    ("os-probe-seam-name-binding-nested-arm-mixed-scope",
     os.path.join("..", "os",
                  "test_probe_seam_name_binding_nested_arm_mixed_scope.py"),
     6),
    # R2553 - a plain with-as binding is NAMED with-as:<scope> instead of a
    # refusal whose reason is None, two SEQUENTIAL nested groups under one arm
    # are folded together and resolve when every leaf agrees or publish both
    # values by full path, and a direct arm binding through ONE module-level
    # constant name resolves to that literal while a name bound twice is named
    # name-mixed:<name>; the arm-mixed answer rides beside it (605 -> 606
    # suites, 4606 -> 4612 criteria).
    ("os-probe-seam-name-binding-arm-mixed-residual-naming",
     os.path.join("..", "os",
                  "test_probe_seam_name_binding_arm_mixed_residual_naming.py"),
     6),
    # R2555: the alias-chain face. A module constant bound to another
    # module constant is followed to a FIXPOINT, a constant declared in the
    # loop own function body is read as that scope own constant, and a
    # multi-group arm whose leaves disagree names the disagreeing group key
    # while every leaf keeps its full path and its value; the residual
    # answer rides beside it (606 -> 607 suites, 4612 -> 4618 criteria).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-chain",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_chain.py"),
     6),
    # R2557: the alias-position face. A walrus binding is an alias edge, one
    # attribute hop on a same-root module constant is followed, and a binding
    # whose every line is later than the loop line is NAMED not-yet-bound
    # instead of being over-resolved; the alias-chain answer rides beside it
    # (607 -> 608 suites, 4618 -> 4624 criteria).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-position",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_position.py"),
     6),
    # R2559: an attribute whose BASE is a parameter or a local is NAMED
    # attr-base-local instead of a module the probe forgot to import, a dotted
    # pkg.mod.ATTR hop is joined on its FULL path, and a walrus or
    # function-level helper constant is read rather than called missing; every
    # shipped answer rides beside it (608 -> 609 suites, 4624 -> 4630
    # criteria).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-base",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_base.py"),
     6),
    # R2561: the attribute-predicate face takes the base text from the ACTUAL
    # binding the loop followed, so a subscript or call base is published as its
    # own text and is never a question mark, reads a walrus attribute edge
    # inside a function body, joins a package own __init__.py as well as
    # <mod>.py, and reads a with-as helper binding; every shipped answer rides
    # beside it (609 -> 610 suites, 4630 -> 4636 criteria).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-predicate",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_predicate_scope.py"),
     6),
    # R2563: the attribute import-alias face resolves a plain `import m` base
    # instead of reading it silent, resolves `import m as x` and a with-as module
    # binding through the ACTUAL module name instead of calling the alias a
    # local, follows a constant that is an alias of another constant to its
    # literal (and reads name-mixed on two values where the predicate face
    # over-resolved), and follows a `from other import NAME` re-export; every
    # shipped answer rides beside it (610 -> 611 suites, 4636 -> 4642 criteria).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope.py"),
     6),
    # R2565: the from-scope face takes a FROM-imported module (`from pkg import
    # helper`, plain or aliased) as a module base instead of calling it a local,
    # reads a helper constant declared only inside a function body when that
    # function returns it and NAMES it when it does not, and resolves a
    # `with call() as NAME` binding whose call returns a module name while a
    # call returning anything else keeps the shipped attr-with-as word; every
    # shipped answer rides beside it (611 -> 612 suites, 4642 -> 4648 criteria).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-from-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_from_scope.py"),
     6),
    # R2569 call-target face: a with-as context that is a call on an
    # ATTRIBUTE resolves when that method returns a module name and is NAMED
    # otherwise, a function returning its module name through a LOCAL
    # resolves, a relative `from . import helper` resolves against the
    # package own directory, and a constant only a NESTED function binds is
    # NAMED instead of resolved; every shipped answer rides beside it
    # (612 -> 613 suites, 4648 -> 4654 criteria).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-call-target-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_call_target_scope.py"),
     6),
    # R2571 two-level face: a level-bearing from-import resolves against
    # the parent package once an anchor is known, a with-as call on a
    # method defined in ANOTHER module resolves or is NAMED attr-cross-call,
    # a class-body constant resolves through its class path, and a relative
    # FROM-imported NAME is refused with its own word instead of being
    # published as a local; every shipped answer rides beside it
    # (614 -> 615 suites, 4660 -> 4666 criteria).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-two-level-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_two_level_scope.py"),
     6),
    # R2573 class-base face: a class constant inherited from a base
    # class in the same module resolves through the subclass path, an
    # absolute FROM-imported CLASS resolves through its class path, a
    # cross-module with-as method returning self.NAME resolves, and a
    # receiver bound by a FROM-import alias is found; every shipped
    # answer rides beside it (615 -> 616 suites, 4666 -> 4672).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-class-base-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_class_base_scope.py"),
     6),
    # R2575 class-source face: a base class imported from ANOTHER module
    # resolves through the subclass path (cycle-guarded, depth-bounded), a
    # method returning an inherited class attribute through self is re-read
    # through that cross table, a module value bound by a call returning a
    # class attribute resolves as a with-as receiver, and a class-constant
    # alias resolves to its literal to a fixpoint; every shipped answer rides
    # beside it (616 -> 617 suites, 4672 -> 4678).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-class-source-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_class_source_scope.py"),
     6),
    # R2577 module-alias-chain face: a module-level value bound by an alias
    # chain ending at a call resolves as a with-as receiver, a module-level
    # function returning a class attribute resolves while one returning a
    # non-module literal is refused, a class constant aliasing a FROM-imported
    # constant resolves, and a chain ending at a name bound nowhere is NAMED
    # with that name; every shipped answer rides beside it
    # (617 -> 618 suites, 4678 -> 4684).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-chain-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_chain_scope.py"),
     6),
    # R2579 module-alias-attribute face: an alias chain whose FINAL link is an
    # attribute naming a module, a module-level function returning a NAME bound
    # to a class attribute, and a with-as context that is a CALL on an alias
    # chain name; every shipped answer rides beside it
    # (618 -> 619 suites, 4684 -> 4690).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_scope.py"),
     6),
    # R2583 module-alias-attribute-alias face: an attribute head bound by a
    # plain module alias, a two-step attribute path, and a with-as call
    # context on a FROM-imported function name; every shipped answer rides
    # beside it (619 -> 620 suites, 4690 -> 4696).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_scope.py"),
     6),
    # R2585 walrus-head / level-bearing-import face: a module alias head bound
    # by a walrus, a with-as call context on a RELATIVE FROM-imported function
    # name, a relative non-function refused with its own word, and a relative
    # module alias head; every parent answer rides beside it
    # (622 -> 623 suites, 4708 -> 4714).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_scope.py"),
     6),
    # R2586 archive-fold face: the stamped-but-never-logged decision also
    # counts a folded round's block in logs/state-log-archive-*.md, read
    # through the same owning-label law, while a round logged nowhere still
    # reads queue_only and the sequence checks stay on the live log
    # (623 -> 624 suites, 4714 -> 4720).
    ("os-state-seq-archive",
     os.path.join("..", "os", "test_state_seq_archive.py"),
     6),
    # R2587 module-level-branch walrus face: a walrus bound inside a
    # module-level if/else/try body is followed and names the branch it was
    # read in, two branches are named ambiguous rather than resolved, a
    # function-body walrus keeps the shipped refusal, and every parent answer
    # rides beside it (624 -> 625 suites, 4720 -> 4726).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-branch-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_branch_scope.py"),
     6),
    # R2588 elif/with walrus face: a walrus bound inside a module-level elif
    # section or a module-level with body is followed and names the branch it
    # was read in, while a for body and a branch nested inside another branch
    # keep the shipped refusal and publish no branch read; every parent answer
    # rides beside it (625 -> 626 suites, 4726 -> 4732).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-branch-elif-with-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_branch_elif_with_scope.py"),
     6),
    # R2590 while/match walrus face: a walrus bound inside a module-level while
    # body or inside a match case body is followed and names the branch it was
    # read in, two case bodies binding one name refuse as
    # attr-module-alias-ambiguous: naming BOTH cases, and a for body plus a
    # branch nested inside another branch keep the shipped refusal with no
    # branch read; every R2587 and R2588 answer rides beside it
    # (626 -> 627 suites, 4732 -> 4738).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-branch-elif-with-while-match-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_branch_elif_with_while_match_scope.py"),
     6),
    # R2592 while-else / nested-case walrus face: a walrus bound in a
    # module-level while else section resolves and is named branch:M@while_else,
    # a lone match nested one level in a while body resolves and is named
    # branch:M@while>case, two while bodies binding one name refuse as
    # attr-module-alias-ambiguous: naming BOTH whiles, and a for body plus a
    # with body or a two-deep branch nested in a while keep the shipped
    # refusal with no branch read; every R2590 answer rides beside it
    # (627 -> 628 suites, 4738 -> 4744).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-branch-elif-with-while-match-while-else-nested-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_branch_elif_with_while_match_while_else_nested_scope.py"),
     6),
    # R2594 per-match ordinal walrus face: each lone match nested in a while
    # body carries its OWN ordinal so two matches refuse as
    # attr-module-alias-ambiguous: naming BOTH (while>case and while2>case),
    # and a match nested in a while else section resolves and is named
    # branch:M@while_else>case; a for body, a for else section, a with body or
    # a two-deep branch nested in a while, and a match nested two levels deep
    # keep the shipped refusal with no branch read; every R2585/R2588/R2590/
    # R2592 answer rides beside it (628 -> 629 suites, 4744 -> 4750).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-branch-elif-with-while-match-while-else-nested-match-ordinal-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_branch_elif_with_while_match_while_else_nested_match_ordinal_scope.py"),
     6),
    # R2675 unique-ordinal walrus face: the match ordinal is unique ACROSS
    # matches and whiles, so one while with two matches plus a second while
    # with one match names THREE distinct labels (while>case, while2>case,
    # while2_body>case) instead of two; a while else section names its second
    # match while_else2>case rather than the join artifact while_elsem2>case;
    # a match in a for body nested in a while, a match in a while inside a
    # while and an if nested in a match case keep the shipped refusal with no
    # branch read; every R2585/R2588/R2590/R2592/R2594 answer is carried on
    # the row by asking all five parents (654 -> 655 suites, 4900 -> 4906).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-branch-elif-with-while-match-while-else-nested-match-ordinal-unique-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_branch_elif_with_while_match_while_else_nested_match_ordinal_unique_scope.py"),
     6),
    # R2676 prefix-free ack index face: the R2675 labels were distinct but not
    # tellable apart by a prefix - on the three-binding fixture `while2` named
    # TWO labels and `while` named all three. Every label stays byte for byte
    # and each one now publishes the SHORTEST prefix of itself that names
    # exactly one label in the SAME reason, so the published prefixes are
    # prefix-free among themselves (655 -> 656 suites, 4906 -> 4912).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-branch-elif-with-while-match-while-else-nested-match-ordinal-unique-prefix-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_branch_elif_with_while_match_while_else_nested_match_ordinal_unique_prefix_scope.py"),
     6),
    # R2679: the R2678 ack index could publish COVERED while a label was
    # unnameable, because prefix_free only sees PUBLISHED prefixes. Two shapes
    # were measured first: ['x','xy'] (strict prefix of a sibling) and ['a','a']
    # (the same string twice) each read prefix_free True with a non-empty
    # ack_unmatched. This face names every unnameable label with its own word
    # and withholds the covered word whenever one exists (656 -> 657 suites,
    # 4912 -> 4918).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-branch-elif-with-while-match-while-else-nested-match-ordinal-unique-prefix-unnameable-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_branch_elif_with_while_match_while_else_nested_match_ordinal_unique_prefix_unnameable_scope.py"),
     6),
    # R2682: the R2679 strict-prefix word named only the FIRST sibling, so
    # a caller could not count the labels that outrank it. This face names
    # EVERY sibling in published order while the single-sibling word and
    # the duplicate count stay byte for byte (657 -> 658 suites,
    # 4918 -> 4924).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-branch-elif-with-while-match-while-else-nested-match-ordinal-unique-prefix-unnameable-siblings-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_branch_elif_with_while_match_while_else_nested_match_ordinal_unique_prefix_unnameable_siblings_scope.py"),
     6),
    # R2685: the strict-prefix word joined its siblings with a bare
    # comma that nothing escaped, so the unnameable word for one label
    # carrying that separator was byte for byte the two-sibling word and
    # ONE sibling read as TWO. This face escapes the escape character
    # first and the list separator second, publishes the round trip so
    # the sibling count is a reading, and keeps the two-sibling word, the
    # single-sibling word and the duplicate count byte for byte
    # (658 -> 659 suites, 4924 -> 4930).
    ("os-probe-seam-name-binding-arm-mixed-residual-alias-attribute-import-alias-scope-module-alias-attribute-alias-walrus-relative-branch-elif-with-while-match-while-else-nested-match-ordinal-unique-prefix-unnameable-siblings-escaped-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_name_binding_arm_mixed_residual_alias_attribute_import_alias_scope_module_alias_attribute_alias_walrus_relative_branch_elif_with_while_match_while_else_nested_match_ordinal_unique_prefix_unnameable_siblings_escaped_scope.py"),
     6),
    # R2689: the R2685 face escapes the escape character and the list
    # separator but NEVER the part joiner, so one label named
    # `ab+duplicate:2` published byte for byte the word a real sibling plus a
    # real duplicate part publishes, and parsing that word recovered ['ab']
    # with the whole tail lost. This face escapes the escape character
    # first, the list separator second and the part joiner third, publishes
    # BOTH readings a word carries (the siblings and the duplicate count),
    # and keeps the comma word, the two-sibling word, the single-sibling
    # word and the duplicate words byte for byte (659 -> 660 suites,
    # 4930 -> 4936).
    ("os-probe-seam-unnameable-part-joiner-escaped-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_unnameable_part_joiner_escaped_scope.py"),
     6),
    # R2692 dialect-marked ack face: R2685 published the SAME word
    # strict-prefix-of:ab+duplicate:2 for the one-label shape and for the
    # genuine sibling-plus-copy shape, and neither publisher stamps which
    # dialect produced a word, so a consumer holding a pre-R2689 string
    # reads siblings ['ab'] plus duplicate 2 and cannot tell what was
    # meant. This face writes the marker dialect:1 as the FIRST part of
    # every word, reads the marker back from the bytes, keeps the body
    # byte for byte what R2689 published, and parses a marker-less legacy
    # word exactly as R2689 does (660 -> 661 suites, 4936 -> 4942).
    ("os-probe-seam-unnameable-dialect-marker-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_unnameable_dialect_marker_scope.py"),
     6),
    # R2698: the R2692 marker names the dialect but nothing validated the tag
    # it names, so a word from a FUTURE dialect was silently read as a LEGACY
    # word (body verbatim, then parsed by the legacy law) and a doubled marker
    # was accepted as this face own output. This face refuses an unknown tag by
    # name and a doubled marker by count, reports no body and no readings for a
    # refusal, and keeps every legacy word and every R2692-published word byte
    # for byte (661 -> 662 suites, 4942 -> 4948).
    ("os-probe-seam-dialect-tag-guard-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_dialect_tag_guard_scope.py"),
     6),
    # R2701 product face on the R2698 seed: the R2698 guard validated the
    # dialect TAG and left the SHAPE unchecked, so a bare marker was read back
    # with the marker as its own body, an empty body part read as an empty
    # body, and any body text at all was accepted as a tag-1 word. This face
    # refuses a marked word whose body is absent, empty, or outside the three
    # shapes it publishes (strict-prefix-of, a counted duplicate with n >= 2,
    # or that pair in order), naming the shape it found, while every legacy
    # word and every published word keeps its bytes (662 -> 663 suites,
    # 4948 -> 4954).
    ("os-probe-seam-dialect-shape-guard-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_dialect_shape_guard_scope.py"),
     6),
    # R2704 product face on the R2701 seed: the R2701 guard validated the
    # SHAPE and left the CANONICAL FORM unchecked, so 'duplicate:02' read back
    # exactly as 'duplicate:2' and 'strict-prefix-of:ab,ab' was accepted as a
    # sibling list the publishing face never emits; a fourth measurement found
    # the R2701 face RAISED ValueError on a superscript two instead of
    # refusing it, repaired at that birth site here. This face refuses a
    # counted duplicate written non-canonically and a sibling list naming one
    # label twice, naming the form found, while every legacy word and every
    # published word keeps its bytes (663 -> 664 suites, 4954 -> 4960).
    ("os-probe-seam-dialect-canonical-guard-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_dialect_canonical_guard_scope.py"),
     6),
    # R2706 product face on the R2704 seed: the R2704 guard validated the
    # canonical form of a count and a sibling list but never the ESCAPES a
    # sibling label carries, so a backslash before a letter read back exactly
    # as the plain label ('a\bc' -> ['abc'], byte for byte what 'abc' gave)
    # and a trailing lone backslash was kept as text rather than refused. This
    # face refuses both, naming the form found, while the three escapes the
    # publishing face emits (itself, the list separator, the part joiner) keep
    # their bytes and readings and every legacy word is untouched
    # (664 -> 665 suites, 4960 -> 4966).
    ("os-probe-seam-dialect-escape-guard-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_dialect_escape_guard_scope.py"),
     6),
    # R2710: the escape walk covered the strict-prefix sibling text alone, so
    # an escape inside the MARKER part was never looked at (the word read as
    # legacy) and an illegal escape inside a DUPLICATE tail was named by the
    # shape law alone while the escaped part joiner lost its raw bytes. Two
    # rules now name those forms without moving any earlier reading
    # (665 -> 666 suites, 4966 -> 4972 criteria).
    ("os-probe-seam-dialect-marker-escape-guard-scope",
     os.path.join(
         "..", "os",
         "test_probe_seam_dialect_marker_escape_guard_scope.py"),
     6),
    # R2595 birth-site repair of the round export driver health term: it
    # demanded log_lines_in_window == substantive_non_idle_mention_lines, which
    # the recompute caliber can never satisfy once one tokens line sits in the
    # window, so a healthy refresh read ok=False and exit 2 (found by the R2595
    # battery as os-export-driver-queue-face AC-EDQF2 + AC-EDQF5 red). The term
    # now compares the document's whole self_drive block with a fresh recompute
    # at call time (629 -> 630 suites, 4750 -> 4756).
    ("os-export-driver-self-drive-health",
     os.path.join("..", "os", "test_export_driver_self_drive_health.py"), 6),
    # R2596 product face on the R2595 seed: the repaired health term re-read
    # the tree a SECOND time after the write, so one log line appended in
    # between made a healthy refresh read ok=False, and the printed
    # queue_bytes was never proved against the file on disk. The block is now
    # stamped once and the two causes are named apart (DRIFT-UNDER-WRITE vs
    # DOC-DOCTORED), the byte pair is asserted, and one refresh emits exactly
    # one verdict word (630 -> 631 suites, 4756 -> 4762).
    ("os-export-driver-health-verdict",
     os.path.join("..", "os", "test_export_R2431_health_verdict.py"), 6),
    # R2714: the shipped capture ritual runs a suite twice and lands one
    # utf-8 LF body for its OWN callers, but nothing refuses arbitrary
    # evidence bytes at capture time - the shipped normaliser rewrites CRLF
    # silently, the shipped decode replaces a bad byte and loses its offset,
    # and the census family only names the artifact on the NEXT battery.
    # This face refuses at CALL time with its own codes and measured
    # counters, and lands only clean bytes through one atomic write with a
    # read-back (667 -> 668 suites, 4978 -> 4984 criteria).
    # (AC-EUC1..AC-EUC6 pinned in state/queue/tech.md:689 at R2494.)
    ("os-evidence-utf8-capture",
     os.path.join("..", "os", "test_evidence_utf8_capture.py"), 6),
    # R2716: the shipped capture guard refuses CRLF, lone CR and non-utf-8
    # bytes, but MEASURED on it a payload beginning with a UTF-8 BOM LANDS
    # while battery_followup.eol_state then reads bom=True and eol_ok=False
    # on that very file, and a payload carrying NUL LANDS with nul=1
    # measured and never enforced. This face asks that shipped eol law at
    # CALL time on the same bytes and refuses both shapes with its own
    # codes and counters, landing only through the shipped face unchanged
    # (668 -> 669 suites, 4984 -> 4990 criteria).
    # (AC-EBOM1..AC-EBOM6 pinned in state/queue/tech.md:691 at R2714.)
    ("os-evidence-utf8-capture-bom-guard",
     os.path.join("..", "os", "test_evidence_utf8_capture_bom_guard.py"), 6),
    # R2718: MEASURED on the shipped pair of capture faces a payload whose
    # last line is UNTERMINATED still LANDS on BOTH readers (bytes=18 on a
    # two-line fixture), so an evidence file can end mid-line while every
    # downstream line reader counts that fragment as a line. This face
    # refuses that tail with its own code and the measured byte count while
    # handing every other payload to the pair unchanged, and names its one
    # positive decision - a ZERO-byte payload is ACCEPTED and landed empty
    # (669 -> 670 suites, 4990 -> 4996 criteria).
    # (AC-ETAIL1..AC-ETAIL6 pinned in state/queue/tech.md:692 at R2716.)
    ("os-evidence-capture-tail-guard",
     os.path.join("..", "os", "test_evidence_capture_tail_guard.py"), 6),
    # R2720: MEASURED on the shipped trio a payload can carry TWO shapes at
    # once and only the FIRST code is reported - NUL plus an unterminated
    # tail reads only E_EBOM_NUL, BOM plus a tail reads only E_EBOM_BOM, and
    # CRLF plus NUL reads only E_EBOM_NUL - so an operator fixes one defect,
    # retries and is told about the next one only then. This face reports
    # EVERY shape a payload earns with its own counter in the shipped
    # precedence order, beside the shipped first code asked at CALL time
    # (670 -> 671 suites, 4996 -> 5002 criteria).
    # (AC-ECMP1..AC-ECMP6 pinned in state/queue/tech.md:693 at R2718.)
    ("os-evidence-capture-compound-refusal",
     os.path.join("..", "os", "test_evidence_capture_compound_refusal.py"), 6),
    # R2723: the compound report own shape ORDER was a hardcoded constant tuple
    # while the first code was asked from the shipped chain at CALL time, so a
    # precedence change could make the two disagree silently. This face DERIVES
    # the order at call time by probing each of the fifteen shape pairs through
    # the shipped chain and reading the winner off the answer, then refusing a
    # relation that is not total instead of guessing (671 -> 672 suites,
    # 5002 -> 5008 criteria).
    # (AC-ECORD1..AC-ECORD6 pinned in state/queue/tech.md:694 at R2720.)
    ("os-evidence-capture-precedence-derived",
     os.path.join("..", "os", "test_evidence_capture_precedence_derived.py"), 6),
    # R2725: the derivation covers exactly the SIX shapes the shipped chain
    # names today, so an earned shape whose code is outside that table is
    # invisible to the detector while the first code still names it - a payload
    # earning only the unknown shape read ACCEPT, and a compound payload
    # published the unknown code beside a list that omitted it. This face
    # REFUSES any first code outside the six known shapes and names it first
    # (672 -> 673 suites, 5008 -> 5014 criteria).
    # (AC-EPDU1..AC-EPDU6 pinned in state/queue/tech.md:695 at R2723.)
    ("os-evidence-capture-precedence-unknown-shape",
     os.path.join("..", "os",
                  "test_evidence_capture_precedence_unknown_shape.py"), 6),
    # Keeps every published shape list NAMES-ONLY and carries the code no name
    # can place in its own field (673 -> 674 suites, 5014 -> 5020 criteria).
    # (AC-EPTYP1..AC-EPTYP6 pinned in state/queue/tech.md:697 at R2725.)
    ("os-evidence-capture-precedence-shape-typing",
     os.path.join("..", "os",
                  "test_evidence_capture_precedence_shape_typing.py"), 6),
    # Derives the parity wire caller set from the tree at CALL time and names
    # each binding BOUND / UNBOUND / OUT-OF-SCOPE, so a closeout handing in
    # another document's composition is named rather than run
    # (674 -> 675 suites, 5020 -> 5026 criteria).
    # (AC-CEPB1..AC-CEPB6 pinned in state/queue/tech.md:702 at R2501.)
    ("os-closeout-export-parity-wire-binding-consumer",
     os.path.join("..", "os",
                  "test_closeout_export_parity_wire_binding_consumer.py"), 6),
    # Asks the shipped difference law at CALL time and publishes its answer
    # unchanged, then names an order-only difference by the FIRST key that
    # moved beside that answer - the shipped law reads the shape word "bytes"
    # for a reordered document, so an operator was told nothing
    # (675 -> 676 suites, 5026 -> 5032 criteria).
    # (AC-DFOB1..AC-DFOB6 pinned in state/queue/tech.md:703 at R2501.)
    ("os-export-parity-difference-order-field",
     os.path.join("..", "os",
                  "test_export_parity_difference_order_field.py"), 6),
    # R2779 shipped tools/ship_checklist.py with eight criteria of its own and
    # NO battery row, so its gate was the only thing guarding it. This suite
    # puts every one of them under the battery, and it runs in a PRIVATE world
    # because AC-SCL7 is a negative control that removes an evidence file - the
    # real preview/ tree is never touched by a test run.
    # (AC-SCL1..AC-SCL8 pinned in src/os/backlog.md at R2779, BEFORE the tool.)
    ("os-ship-checklist",
     os.path.join("..", "os", "test_ship_checklist.py"), 8),
    # R2780: every window since R2431 shipped a BESPOKE export driver whose three
    # CEO lines were typed in, so the face kept narrating its own round (at the
    # R2780 close it read tick 2780 while ceo_face.current still described
    # R2779). export_round.py derives all three lines from live files instead.
    # (AC-EXPW1..AC-EXPW6 pinned in src/os/backlog.md at R2780 BEFORE the code.)
    # R2805 added AC-EXPW7..AC-EXPW10: a meta board page must never occupy the
    # CEO latest-artifact slot, the exclusion must be auditable on the face, and
    # the gate must carry both. The row therefore declares ten.
    # R2834 added AC-EXPG1..AC-EXPG5: the exporter asks the round-main shape law
    # itself before it publishes, and the one-off state appenders retire with a
    # measured zero-caller proof. The row therefore declares eighteen.
    # R2878 added AC-EXPA1/AC-EXPA2: the argument guard is a criterion instead of
    # a hand measurement (renamed from the R2877 pin's AC-EXPW11/AC-EXPW12, which
    # were already taken). The row therefore declares twenty.
    # R2895: twenty-four - AC-EXPE1..AC-EXPE4 pin the CEO face's evidence line
    # and its note, and the suite now grades its own registry unit count so this
    # number cannot drift from what is printed.
    # R2896: twenty-seven - AC-EXPD1..AC-EXPD3 pin the pair line's own date and
    # the ONE formatter both derivations call, measured with three arms (dated
    # clean, date-less red, wrong date red).
    # R2897: thirty - AC-EXPD4..AC-EXPD6 move the ORDERING stamp from the
    # filesystem clock to the committer time of the last committed content
    # change, with uncommitted/untracked/non-git falling back to mtime.
    # R2898: thirty-three - AC-EXPD7..AC-EXPD9 publish WHICH clock the date came
    # from ('commit' / 'mtime'), grade that marker in both directions, and hold
    # the date group, the board exclusion and the evidence line in place.
    # R2899: thirty-six (+3) - AC-EXPD10..AC-EXPD12 make the line state when its
    # two halves carry different (date, clock), with an agreeing-pair negative
    # control and a red control that strips the note from the face.
    # R2901: the note's tag reads `later=` because what it measures is the half
    # with the later STAMP; a re-save with identical bytes moves the stamp and no
    # number on the line moves with it, so the retired `newer=` word is refused.
    # R3310 grew it to 53: AC-EXPW21 is the headline PREFERENCE law - a round's
    # own observation scan is a legal headline but never the artifact, so both
    # CEO-face readers prefer the first non-meta headline of the newest round
    # (measured at R3309: the published current named the GROUP SCAN line while
    # every check read PASS). The meta shape is ledger_lines' one definition.
    ("os-export-round",
     os.path.join("..", "os", "test_export_round.py"), 55),
    # R2806: tools/payment_gate_report.py renders the face that decides whether
    # the 19.9 channel may be connected, and all 690 registered suites were
    # measured to mention ZERO of its AC-PAYG1..AC-PAYG8 tokens, so it was
    # guarded only by its own --check. The suite drives the SHIPPED
    # pay/adapters.py and pay/v3.py itself (two channels positive, three legacy
    # negatives, one V3 positive with four headers, four V3 negatives including
    # trade_state NOTPAY) and compares its own recomputation against the landed
    # payload, so a tool that prints green while the suite recomputes red is red.
    # (AC-PAYGB1..AC-PAYGB9 pinned in src/os/backlog.md at R2806 BEFORE the
    # suite existed; a pre-registration run read exactly one red - the registry
    # assertion - which is the proof that sub-check carries weight. R2817 added
    # AC-PAYGB10/11 for the stale-price false green measured at R2816, so the
    # row moves 9 -> 10 and its own pre-registration run read exactly that row.)
    # R2860: that move was ONE short. R2817 added TWO criteria (PAYGB10 and
    # PAYGB11) and the row went 9 -> 10, so the row and the suite's own literal
    # "declares 10" agreed with each other and with nothing else. The suite's
    # own inventory is AC-PAYGB1..11 (PAYGB9b/9c are sub-assertions of 9), so
    # the row moves 10 -> 11 and the literal left the suite (AC-PER1/AC-PER3).
    # R3610: AC-PGM1..3 join as 12..14 - the audit's import law now resolves
    # from disk, AC-PAYG1 no longer echoes the verdict, and the landed face
    # owes a green --check; the suite prints 14 criteria, so the row moves
    # 11 -> 14.
    # R3611: AC-PGM4..6 join as 15..17 - the face writer carries the ROOT
    # landing guard, a scratch run prints SKIPPED scratch and leaves this
    # root's export untouched, and the writer stays single-call with both
    # paths; the suite prints 17 criteria, so the row moves 14 -> 17.
    ("os-payment-gate-report",
     os.path.join("..", "os", "test_payment_gate_report.py"), 17),
    # R2807: tools/qa_log.py writes every window's evidence (tools/battery_shard.py
    # calls its do_write directly) yet all 691 registered suites covered zero
    # AC-QAL* tokens, so its seven criteria were guarded only by its own
    # --selftest. AC-QALB8 holds the defect measured this window: a BOM-less
    # UTF-16 source was accepted, landed NUL bytes and reported VERDICT PASS
    # while both this tool and the writer census named the result utf-8/lf.
    # R3213 (AC-QAL12): the writer's NAME face could create a file no reader
    # enumerates - fifty-five shipped faces filter endswith(".log") and qa/
    # NAME without the suffix landed in the healthy dialect while all of them
    # skipped it. The write face now refuses; the reader face stays open so the
    # one existing suffixless artifact keeps reading. Three criteria (15..17).
    # R3214: the one in-place qa/ door (battery_shard.stream_evidence) takes a
    # full path and asked neither the name nor the place question. It now
    # refuses a suffixless name and a path outside qa/. Three more (18..20).
    # R3215: the destination had no law either - do_write and write_atomic took
    # any directory while every reader enumerates qa/*.log only, so a .log
    # inside the repo but outside qa/ landed in the healthy dialect and was
    # never judged. The place is now judged at the one choke point both faces
    # pass through, and the default is resolved at call time. Three (21..23).
    # R3216: the same-name rewrite used to be silent - the only receipt named
    # the new bytes, so the evidence replaced a moment earlier survived nowhere
    # (measured: 72 rewrite events over 69 shipped *.log paths, old sha16 gone
    # from disk; the census read class=tee for both versions). A refusal was
    # measured too expensive, so the door announces old_bytes/old_sha16. Three
    # more criteria (24..26), one registry row.
    # R3217: that announcement was stdout only and no face kept it (13 of 14
    # executable faces print to screen, one captures), so the writer now appends
    # one JSON record per rewrite to a ledger outside qa/. Three more criteria
    # (27..29): the record's fields, the ledger's place, a lost record answering
    # rc=2.
    # R3218: that ledger was write-only - exactly one file in the tree named it
    # and that file is the writer, so a corrupt, stale or absent ledger answered
    # nothing to any face. --ledger-check [PATH] is the read half (AC-QALB30..32):
    # rows/names/bad/stale/missing on one line, one detail line per defect.
    # R3220 added AC-QALB34..35, the chain between adjacent records (33 -> 35).
    ("os-qa-log",
     os.path.join("..", "os", "test_qa_log.py"), 35),
    # R3208: src/os/state.json carries the canonical CRLF dialect its readers
    # require, but the path was not pinned in .gitattributes - so a checkout
    # running with core.autocrlf=false materialized the whole carrier as bare
    # LF (measured bytes=59808 crlf=0 bare_lf=78 against live 59886/78). The
    # closeout gate refused that drift twice (R3204 bare_lf=49, R3207 70) and
    # both times it was repaired by hand; the second half was that the new
    # fold door silently re-landed an LF carrier while its sibling refused it.
    # No registered suite held either face, so this one pins the file's
    # dialect in git and the fold's refusal of a carrier that lost it.
    # R3209 added the SCOPE half: four more carriers flip dialect under a
    # checkout but their own readers were measured to answer the same on both,
    # so the law is "pin the hard readers, never decorate", held by AC-CDPIN5..7.
    # R3210 kept the table hand-written (a refusal-code scan reaches 2 of 5
    # rows) and closed the other direction instead: AC-CDPIN8 holds table<->law
    # both ways plus a scan disposition, so a new pin cannot skip the table.
    ("os-carrier-dialect-pin",
     os.path.join("..", "os", "test_carrier_dialect_pin.py"), 8),
    # R2808 added the nul-bytes class to the writer census and re-froze the
    # baseline, but the new rule was guarded only by the tool's own --check and
    # by two census suites whose expectations derive from BASELINE_CLASSES on
    # BOTH sides - so adding or deleting a class cannot redden either of them.
    # No registered suite therefore verified, by import, that thirteen BOM-less
    # UTF-16 evidence files had once been certified `tee`. This suite holds both
    # classifiers side by side on identical bytes (AC-NULC2), pins the branch
    # order that keeps the ps-utf16 name and its refusal face intact (AC-NULC1),
    # and proves the class is quiet when baselined by name while a newly
    # appearing NUL file still flags (AC-NULC3).
    # (AC-NULC1..AC-NULC6 pinned in src/os/backlog.md at R2808 BEFORE the suite
    # existed; AC-NULC7 is the registry-declaration criterion added here and
    # disclosed as such. The pre-registration run read exactly one red - the
    # registry assertion - which is the proof that sub-check carries weight.)
    ("os-census-nul-class",
     os.path.join("..", "os", "test_census_nul_class.py"), 7),
    # R2811: tools/ceo_blockers.py renders preview/ceo-blockers.{html,json} -
    # the one page that tells the CEO what only he can unblock - and carries
    # nine criteria AC-CBX1..AC-CBX9 in AC_CBX. Importing the shipped registry
    # read 693 suites / 5181 criteria and not one of them held an AC-CBX*
    # token, so the face was guarded only by its own --check, and nothing made
    # that check run. The cost was measurable at open: the landed page still
    # said "Tick 2770" while state.json read tick 2810, forty rounds of drift
    # on the CEO's own unblock page with no gate red. This suite re-proves each
    # shipped criterion in a private world AND requires it to redden on a
    # tamper, and AC-CBXB10 holds the measured defect: a page one tick behind
    # the state fails AC-CBX9 until it is re-rendered.
    # (AC-CBXB1..AC-CBXB11 pinned in src/os/backlog.md at R2811 BEFORE the
    # suite existed. The pre-registration run read exactly one red - the
    # registry assertion, AC-CBXB11 - which is the proof that sub-check
    # carries weight.)
    # R2860: AC-CBXB0 is a criterion of its own, not a sub-assertion - it is
    # numbered B0 (its own id) and it grades isolation, the same class as
    # AC-PAYGB9c and AC-EXPW6, so the suite's own inventory is CBXB0..CBXB11 =
    # 12 and the row, which had echoed the suite's literal, moves 11 -> 12.
    ("os-ceo-blockers",
     os.path.join("..", "os", "test_ceo_blockers.py"), 12),
    # R2780: the group ledger writes wildcard forms ("no reply cites
    # D-20261114-0x") and a token regex without a right-hand boundary harvests
    # D-20261114-0 out of them, inventing a decision that never existed. Every
    # round's decisions face reads through this scanner.
    # (AC-SFS1..AC-SFS6 written into src/os/backlog.md in the SAME window as the
    # suite, after the repair - disclosed rather than backdated. AC-SFS7 (R3325)
    # pins the ps1 [HB] three lines at the source SKILL.md runs, and the cell is
    # now graded by the suite against its own derived criteria count. AC-SFS8
    # (R3330) pins the dead twin's revival law at the same station: header
    # status plus the divergence clause bound to its substring selectors.)
    ("os-scan-five-still",
     os.path.join("..", "os", "test_scan_five_still.py"), 8),
    # R2781: the official mini-program filing guide landed at R2778 as PROSE and
    # filing is the hard pre-release gate (the bureau must issue the filing
    # number before version release). tools/filing_checklist.py turns that row
    # into an executable page AND cross-checks the row at render time, so the
    # page cannot show a stale count.
    # (AC-FCL1..AC-FCL8 pinned in src/os/backlog.md at R2781 BEFORE the code.)
    ("os-filing-checklist",
     os.path.join("..", "os", "test_filing_checklist.py"), 8),
    # R2783 shipped tools/membership_face.py with six criteria of its own and NO
    # battery row, so its gate was the only thing guarding it: a page that had
    # drifted from the spec could still be the thing a human opened. This suite
    # repoints the module at a private copy of preview/ and re-derives.
    # (AC-MEMF1..AC-MEMF6 pinned in src/os/backlog.md at R2783, BEFORE the tool.)
    # R2818 added AC-MEMF7..AC-MEMF10 for the debt R2816 recorded: the page
    # listed the four spec tiers and NONE of the two products the ruling
    # D-20261116-05 sells, so a buyer opening the membership page saw no
    # permanent ticket at all. Pinned in src/os/backlog.md BEFORE the code.
    ("os-membership-face",
     os.path.join("..", "os", "test_membership_face.py"), 10),
    # R2825 / D-20261116-13 (deadline 2026-11-17 12:00): ONE value-domain module
    # (tools/value_domain.py) imported by all four price faces, so a --check
    # green carries a price, entitlement, period or quota compared against the
    # catalog instead of structural self-consistency. R2816 measured three faces
    # printing PASS over a landed price_cent=1990 against a config reading 990.
    ("os-value-domain",
     os.path.join("..", "os", "test_value_domain.py"), 12),
    # R2819: tools/face_sweep.py carried eleven criteria and NO battery row while
    # driving the read-only --check of EIGHT CEO-openable faces, so the only thing
    # guarding the eight-panel board was the board's own gate and nothing scheduled
    # it. Measured at open: --check read PASS 9/9 over a board stamped
    # 2026-11-15T16:53:40Z while preview/index.html (07:38) and
    # preview/membership-face.html (07:37) had been re-rendered after it, i.e. the
    # board asserted every face gate exited zero about versions nobody measured.
    # AC-FSW10/AC-FSW11 close it in the tool (a face artifact newer than the sweep
    # reddens with the face named; a board carrying no sweep stamp is refused) and
    # this suite re-proves all eleven criteria plus the tamper that gives each its
    # weight. (AC-FSWB1..AC-FSWB10 pinned in src/os/backlog.md at R2819 BEFORE the
    # suite; the pre-registration run read SUITE FAIL 18/19 with exactly AC-FSWB10
    # red, which is the proof this registry criterion carries weight.)
    # R2903 grew this row from ten criteria to thirteen: the money proof must lead the
    # board (its FAIL is a revenue fact), every row must state what its FAIL costs, and
    # the order law is scoped to the table that owns the money row so a fixture world is
    # not forced. The three new legs carry their own red controls.
    # R2905 grew it to fifteen: the money row's sentence must QUOTE its own legs=/tx=
    # reading (a money row whose gate prints no measurement is refused rather than
    # published with an empty bracket), and the consequence must be authored in the row's
    # own tuple so a renamed row cannot keep its meaning by luck.
    # R2906 grew it to seventeen: the other two REVENUE rows (19.9 payment, membership)
    # must quote their own products=/tiers= reading, and the page must state WHY only the
    # revenue rows carry a bracket, with the declared set equal to the rows that carry one.
    # R2907 grew it to eighteen: that sentence was typed, a second authored copy of the
    # declared set that nothing compared - it is now DERIVED from the table and the row
    # labels, and a sentence only a hand edit could produce reddens E_FSW_SCOPE_TYPED.
    # R3069 grew it to nineteen: the read-only --gates reading the opening scan now runs.
    # R3075 grew it to twenty: AC-FSWB20 pins that every shipped row's driver still carries
    # its declared freshness anchor and that the membership-face row is in the table.
    ("os-face-sweep",
     os.path.join("..", "os", "test_face_sweep.py"), 20),
    # R2782 shipped tools/money_path_demo.py with the same hole - the 19.9 money
    # path page was guarded only by its own --check, which cannot catch a page
    # whose derivation changed under it.
    # (AC-MPD1..AC-MPD6 pinned in src/os/backlog.md at R2782, BEFORE the tool.)
    ("os-money-path-demo",
     os.path.join("..", "os", "test_money_path_demo.py"), 6),
    # Owed since R2775: tools/first_yuan_path.py carried seven criteria and no
    # battery row. Its carrier table is the whole "is the money path open" claim,
    # so a silent drift in one report would have gone unnoticed.
    # (AC-FYP1..AC-FYP7 pinned in state/queue/tech.md, BEFORE the tool.)
    ("os-first-yuan-path",
     os.path.join("..", "os", "test_first_yuan_path.py"), 7),
    # R2787 shipped tools/lobby_protocol_map.py and, in the same window, its page
    # MEASURED four implemented messages that no acceptance criterion named. R2788
    # wrote those four rows (AC-S20..AC-S23) into the spec and the page now reads
    # uncovered=0 - which makes the page load-bearing for coverage claims and
    # therefore worth a battery row of its own.
    # (AC-LPM1..AC-LPM6 pinned in src/os/backlog.md at R2787, BEFORE the tool.)
    # The lobby session trace shipped with a read-only gate of its own and no
    # battery row, so its six criteria were guarded only by the tool grading
    # itself. AC-LST1..AC-LST6 were pinned at R2790 and AC-LSTB1..AC-LSTB8
    # (the guard shape this suite implements) at R2792, both BEFORE their code.
    ("os-lobby-session-trace",
     os.path.join("..", "os", "test_lobby_session_trace.py"), 9),
    # R2803 shipped src/os/test_first_yuan_chain.py, putting the eight criteria
    # of tools/first_yuan_chain.py under a battery row. The suite drives the
    # real pay/member/ledger modules inside throwaway temp worlds and recomputes
    # the ledger invariant with its own SQL. AC-FYC1..8 were pinned at R2802
    # (before the tool) and AC-FYCB1..8 at R2803 (before this suite).
    # R2903 added AC-FYCF1: the tool's docstring must agree with the measured
    # price relation, graded on doctored copies so it cannot be a constant.
    ("os-first-yuan-chain",
     os.path.join("..", "os", "test_first_yuan_chain.py"), 13),
    ("os-lobby-protocol-map",
     os.path.join("..", "os", "test_lobby_protocol_map.py"), 6),
    # R2794 shipped tools/ledger_reconcile_face.py (the double-entry self-check
    # rendered as a page) and closed with an explicit debt: no battery row, so
    # AC-LRC1..AC-LRC6 were guarded only by the tool grading itself.
    # (AC-LRC1..AC-LRC6 pinned in src/os/backlog.md at R2794 BEFORE the tool;
    # AC-LRB1..AC-LRB8, the guard shape this suite implements, pinned at R2795
    # BEFORE this suite.) The suite drives the real gate twice - clean, then
    # with module paths pointed at a tampered private copy.
    ("os-ledger-reconcile-face",
     os.path.join("..", "os", "test_ledger_reconcile_face.py"), 9),
    # R2796. tools/deliverable_index.py gates the CEO ENTRY PAGE with
    # AC-DIX1..AC-DIX14 and had no battery row, so the one page every window
    # re-renders was guarded only by the run that rendered it. AC-DIX1..14
    # pinned in src/os/backlog.md at R2796 BEFORE this suite. Every check
    # re-derives its fact independently (from the private world or from disk)
    # instead of replaying the tool's verdict, and AC-DIX1 / AC-DIX3 carry
    # negative controls so a criterion nobody can redden is not counted.
    # R2804: the count moved 14 -> 16 when the two-page interlock was broken and
    # the ownership of the snapshot contract moved into this suite (AC-DIX3 now
    # names AC-DIX7 as the row the verdict tamper reddens, and AC-DIX3b is the
    # label-removal control). Counted from the suite's own announcement.
    # R2883: 16 -> 18. AC-DIX17 (an html-only face is listed and labelled, not
    # dropped) and AC-DIX18 (its negative control) joined the suite when the
    # band universe moved from "every pair" to "every html face".
    # R3232: 18 -> 20. AC-DIX19 (the static CEO page prints the export's census
    # moment) and its negative control (an --apply the page never followed must
    # redden the gate) joined when tools/deliverable_index.py gained the derived
    # claims band. Counted from the suite's own announcement.
    # R3353: 20 -> 23. The announcement was never re-read after the suite gained
    # a third AC-DIX3 arm, a second AC-DIX19 arm, a second AC-CVL1 arm and the
    # AC-CVL2 arm, so a green row read as an undeclared unit disagreement
    # (SHARD red-unit undeclared=os-deliverable-index:23!=20). Measured now: 23
    # arms over 21 gate rows, 23 distinct graded ids. The suite's closing row
    # also names its unit (arms=<n> gate=<n> graded=<n>), so the pair can no
    # longer be read as either unit by accident. Convention unchanged from the
    # rows above: the number is the suite's own announcement total.
    # R3397: the five R3393 byte-width arms AC-BYI1..5 joined the row (23 -> 28
    # arms over the same 21 gate rows). The gate itself was not touched.
    ("os-deliverable-index",
     os.path.join("..", "os", "test_deliverable_index.py"), 28),
    # R2798. tools/battery_shard.py decides whether a FAMILY of suites is green
    # and carried no battery row, so a tool that grades suites was graded only
    # by the run that graded them. AC-BSH1..AC-BSH8 pinned in src/os/backlog.md
    # at R2797 BEFORE the tool; AC-BSGB1..AC-BSGB8 (this guard shape) at R2798
    # BEFORE this suite. The world it mutates is a private temp registry of
    # probe suites, so the repo registry, the sandbox book and the shipped
    # evidence are never written. R2843 adds AC-BSGB9/AC-BSGB10 for the exact
    # label face (the three bare legacy labels reachable by no slice), pinned
    # in src/os/backlog.md before the code: 8 -> 10 criteria.
    # R2851: AC-SK1..AC-SK6 pin the four remaining row skins at the law's
    # owners: 10 -> 16 criteria.
    # R2853: AC-BSGB11 pins the detail counter to the corpus convention
    # (indented line, optional "| " separator) and declares absent detail:
    # 16 -> 17 criteria.
    # R2881: AC-BSGB14 makes an UNDECLARED unit disagreement red by name instead
    # of a footnote - the exact shape of the thirteen labels that sat as carried
    # debt for twenty-three windows. 23 -> 24 criteria, and the suite's own
    # declaration line reads 24 assertions over 24 criteria after the change.
    # R2886: 24 -> 26 (AC-BSGB15/16, the streaming law and the partial-file
    # refusal); R2919: 26 -> 29 (AC-BSGB17/18/19, crit_checked plus the named
    # unchecked population); R2920: 29 -> 30 (AC-BSGB20, the declaration bound
    # to a registry row); R3081: 30 -> 31 (AC-BSGB21, the closing row now
    # carries crit_unchecked so checked+unchecked==executed is readable).
    ("os-battery-shard",
     os.path.join("..", "os", "test_battery_shard.py"), 32),
    # R2845: the OUTPUT-level face of the same question the census asks from
    # source. Four probe suites in a private world classify by the row they
    # really printed, the law and the invocation are imported from the runner,
    # and the world's bytes are unchanged after the audit (AC-SOA1..AC-SOA6).
    ("os-suite-output-audit",
     os.path.join("..", "os", "test_suite_output_audit.py"), 6),
    # R2854. tools/suite_closing_row_census.py is the number this line has
    # quoted for ten windows ("law=568/701/705, non_law=N"), and for all ten
    # it carried NO registered suite. AC-CEN1..AC-CEN6 were pinned BEFORE the
    # file. The law is read from the runner both ways in private worlds (a
    # wrong pattern is REFUSED), eight probe shapes are pinned to the family
    # measured for them, the live tree must PARTITION (law equals the
    # registry size, non_law zero), two runs must read identical bytes, and
    # --quiet-list must drop the naming while keeping the shapes. Worlds are
    # read through subprocesses because the tool imports battery_shard and
    # reconcile_all by bare module name.
    ("os-suite-closing-row-census",
     os.path.join("..", "os", "test_suite_closing_row_census.py"), 24),
    # R2801. tools/battery_shard_report.py - the face that decides whether six
    # FAMILIES are green - shipped with eight criteria and no row, so for two
    # windows it was graded only by the run that rendered it. AC-BSR1..AC-BSR8
    # were pinned at R2799/R2800 BEFORE the tool; AC-BSRB1..AC-BSRB8 (this
    # guard shape) at R2801 BEFORE this suite. It never runs a real family:
    # the machinery is driven with synthetic streams in a private temp world,
    # and the landed report pair, the tool and this registry are stat-signed
    # before and after.
    ("os-battery-shard-report",
     os.path.join("..", "os", "test_battery_shard_report.py"), 32),
    # R3525. R3524 coupled one board-page producer to the CEO face by hand; the
    # census this round found the same birth-site gap on the other three writers
    # of export_round.BOARD_PAGES, so the law is one shared definition
    # (src/os/board_face_landing.py) plus a source census closed over
    # BOARD_PAGES. AC-BFL1..AC-BFL4 were pinned in src/os/backlog.md BEFORE the
    # helper and this suite existed. R3526 added AC-BFL5..AC-BFL7 for the
    # non-board census writer tools/preview_pair_census.py, whose landing can
    # change latest_artifact with no skipped-audit row to show it.
    ("os-board-face-landing",
     os.path.join("..", "os", "test_board_face_landing.py"), 7),
    # R3527. tools/preview_writer_census.py counts the whole class the last
    # three rounds kept repairing one producer at a time: which modules land a
    # preview/*.html page and which re-derive the CEO face in process. Seven
    # arms: writer/reader/closed on a private tree, prose-is-not-closure, the
    # shipped ER.write alias, tamper reddens --check, --check writes nothing,
    # and the first newly closed producer measured by source position.
    # AC-PWC1..AC-PWC5 were pinned in src/os/backlog.md BEFORE the tool existed.
    # R3528. AC-PWC6 grades the second newly closed producer by source position:
    # tools/ledger_reconcile_face.py calls the shared face writer after its own
    # landing (render(write=True)) and never on the --check path, with two
    # negative controls over a deleted and a moved call.
    # R3529. AC-PWC7 grades the third newly closed producer the same way, plus a
    # behaviour arm (one named call, refusals named, no raise) and a scratch arm:
    # tools/lobby_session_trace.py may render the same session into a receipt
    # directory (AC-PPR7) and a scratch render must NOT re-derive the CEO face.
    # R3530. AC-PWC8 grades the fourth newly closed producer by source position:
    # tools/first_yuan_path.py calls the shared face writer after its only
    # landing loop (fh.write(body) over both halves) and never inside
    # cmd_check(), with delete/move negative controls plus a behaviour arm.
    # R3531. AC-PWC9 grades the fifth newly closed producer by source position:
    # tools/filing_checklist.py lands through ONE render() with two modes, so the
    # closure is measured per mode - write=False re-derives nothing, write=True
    # calls the shared face writer after its last landing write - and never
    # inside check(), with delete/move negative controls plus a behaviour arm.
    # R3533. AC-PWC11 grades the seventh newly closed producer by source
    # position: tools/start_here.py (the front door a first visitor opens) calls
    # the shared face writer after the last landing write of its single page
    # pair, never inside check(), with delete/move negative controls, a
    # behaviour arm and a landing-path one-derivation arm.
    # R3536. AC-PWC14 grades the tenth newly closed producer: tools/ugc_gate_report.py
    # lands its single page pair inside write_outputs() and calls the shared face
    # writer after the sizes fixed-point loop (the last JSON landing write sits in
    # the loop body), never inside check(); a scratch render outside this root's
    # preview/ derives nothing, with delete/move negative controls and a
    # landing-path one-derivation arm.
    # R3540 (AC-PWC18): the same four-arm shape now grades
    # tools/journey_demo.py, the 19.9 journey face, whose landing path is one
    # HTML half plus a JSON half inside write_artifacts(); the closure sits after
    # the JSON write and a scratch landing derives nothing.
    # R3541 (AC-PWC19): the same four-arm shape now grades
    # tools/money_path_demo.py, the money-path face, whose landing path is one
    # JSON half plus an HTML half inside write_all(); the closure sits after the
    # HTML write and the guard measures against ROOT's own preview.
    # R3543 (AC-PWC21): the same shape now grades tools/lobby_ws_report.py,
    # whose two landing halves sit inside a sizes fixed-point loop, so the
    # closure must sit after the loop; the pin moves to the measured 79 at
    # R3545 (the 75 stored here was the R3544 measurement, AC-PWC23).
    # R3546 (AC-PWC24): the same shape now grades tools/platform_live_report.py,
    # whose two landing halves also sit inside a sizes fixed-point loop, so the
    # closure sits after it; the pin moves to the measured 83.
    # R3549 (AC-PWC27): the same shape now grades tools/seller_quality_scorecard.py,
    # whose two landing halves also sit inside a sizes fixed-point loop, so the
    # closure sits after it; the pin moves to the measured 95.
    # R3550 (AC-PWC28): the same shape now grades tools/seller_revenue_board.py,
    # whose two landing halves also sit inside a sizes fixed-point loop, so the
    # closure sits after it; the pin moves to the measured 99.
    # R3551 (AC-PWC29): the same shape now grades tools/seller_reviews_board.py,
    # whose two landing halves also sit inside a sizes fixed-point loop, so the
    # closure sits after it; the pin moves to the measured 103.
    # R3552 (AC-PWC30): the same shape now grades tools/seller_ledger_board.py,
    # whose two landing halves also sit inside a sizes fixed-point loop, so the
    # closure sits after it; the pin moved to the measured 107.
    # R3553 (AC-PWC31): the same shape now grades tools/refund_latency_board.py,
    # whose landing halves also sit inside a sizes fixed-point loop, so the
    # closure sits after it; the pin moves to the measured 111.
    # R3554 (AC-PWC32): the same shape now grades tools/answer_revision_board.py,
    # whose landing halves also sit inside a sizes fixed-point loop, so the
    # closure sits after it; the pin moves to the measured 115.
    # R3555 (AC-PWC33): the same shape now grades tools/category_history_board.py,
    # same fixed-point loop, closure after it; the pin moves to the measured 119.
    # R3556 (AC-PWC34): the same shape now grades tools/provider_identity_board.py,
    # same fixed-point loop, closure after it; the pin moves to the measured 123.
    # R3557 (AC-PWC35): the same shape now grades tools/watch_category_mix_board.py,
    # same fixed-point loop, closure after it; the pin moves to the measured 127.
    # R3558 (AC-PWC36): the same shape now grades tools/buyer_answer_wait_board.py,
    # same fixed-point loop, closure after it; the pin moves to the measured 131.
    # R3559 (AC-PWC37): the same shape now grades tools/buyer_cohort_board.py,
    # same fixed-point loop, closure after it; the pin moves to the measured 135.
    # R3560 (AC-PWC38): and tools/buyer_concentration_board.py, same loop, same
    # closure after it; the pin moves to the measured 139.
    # R3561 (AC-PWC39): and tools/buyer_gap_board.py, same loop, same closure
    # after it; the pin moves to the measured 143.
    # R3562 (AC-PWC40): and tools/buyer_ledger_board.py, same loop, same closure
    # after it; the pin moves to the measured 147.
    # R3563 (AC-PWC41): and tools/buyer_months_board.py, same loop, same closure
    # after it; the pin moves to the measured 151.
    # R3564 (AC-PWC42): and tools/buyer_profile_board.py, same loop, same closure
    # after it; the pin moves to the measured 155.
    # R3565 (AC-PWC43): and tools/buyer_rating_pattern_board.py, same loop, same
    # closure after it; the pin moves to the measured 159.
    # R3567 (AC-PWC45): and tools/buyer_watch_months_board.py, same loop, same
    # closure after it; the pin moves to the measured 167.
    # R3568 (AC-PWC46): and tools/category_price_months_board.py, same loop,
    # same closure after it; the pin moves to the measured 171.
    # R3569 (AC-PWC47): and tools/category_question_months_board.py, same loop,
    # same closure after it; the pin moves to the measured 175.
    # R3570 (AC-PWC48): and tools/category_refund_months.py, same loop,
    # same closure after it; the pin moves to the measured 179.
    # R3571 (AC-PWC49): and tools/category_velocity_months_board.py, same loop,
    # same closure after it; the pin moves to the measured 183.
    # R3572 (AC-PWC50): and tools/category_watch_months_board.py, same loop,
    # same closure after it; the pin moves to the measured 187.
    # R3573 (AC-PWC51): and tools/library_board.py, same loop, same closure
    # after it; the pin moves to the measured 191.
    # R3574 (AC-PWC52): and tools/listing_metadata_history_board.py, same
    # loop, same closure after it; the pin moves to the measured 195.
    # R3575 (AC-PWC53): and tools/listing_position_board.py, same
    # loop, same closure after it; the pin moves to the measured 199.
    # R3576 (AC-PWC54): and tools/market_daily_board.py, same loop,
    # same closure after it; the pin moves to the measured 203.
    # R3577 (AC-PWC55): and tools/public_listings_board.py, same loop,
    # same closure after it; the pin moves to the measured 207.
    # R3578 (AC-PWC56): and tools/listing_view_board.py, same loop,
    # same closure after it; the pin moves to the measured 211.
    # R3579 (AC-PWC57): and tools/listing_velocity_board.py, same loop,
    # same closure after it; the pin moves to the measured 215.
    # R3580 (AC-PWC58): and tools/market_price_percentiles.py, same loop,
    # same closure after it; the pin moves to the measured 219.
    # R3581 (AC-PWC59): and tools/listing_price_history_board.py, same loop,
    # same closure after it. R3582 (AC-PWC60): tools/market_provider_months_board.py
    # joins the same shape; the pin moves to the measured 227. R3583 (AC-PWC61):
    # tools/market_relist_months_board.py joins the same shape; the pin moves to
    # the measured 231. R3584 (AC-PWC62): tools/ceo_live_shot.py joins the same
    # shape at its own last landing (the json half), no fixed-point loop in that
    # tool; the pin moves to the measured 235. R3585 (AC-PWC63):
    # tools/ticket_size_board.py, same fixed-point loop, same closure after it;
    # the pin moves to the measured 239. R3586 (AC-PWC64):
    # tools/purchase_dossier_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 243. R3587 (AC-PWC65):
    # tools/refund_exposure_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 247. R3588 (AC-PWC66):
    # tools/refund_propensity_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 251. R3589 (AC-PWC67):
    # tools/repeat_purchase_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 255. R3590 (AC-PWC68):
    # tools/reply_latency_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 259. R3591 (AC-PWC69):
    # tools/search_board.py, same fixed-point loop, same closure after it;
    # the pin moves to the measured 263. R3592 (AC-PWC70):
    # tools/seller_answer_months_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 267. R3593 (AC-PWC71):
    # tools/seller_reply_months_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 271. R3594 (AC-PWC72):
    # tools/seller_rating_months_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 275. R3595 (AC-PWC73):
    # tools/seller_refund_months_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 279. R3596 (AC-PWC74):
    # tools/seller_repeat_months_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 283. R3597 (AC-PWC75):
    # tools/seller_todo_board.py, same fixed-point loop, same closure after it;
    # the pin moves to the measured 287. R3598 (AC-PWC76):
    # tools/seller_supply_board.py, same fixed-point loop, same closure after
    # it; the pin moves to the measured 291. R3599 (AC-PWC77):
    # tools/seller_concentration_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 295. R3600 (AC-PWC78):
    # tools/seller_cohort_board.py, same fixed-point loop, same closure after
    # it; the pin moves to the measured 299. R3601 (AC-PWC79):
    # tools/similar_listing_board.py, same fixed-point loop, same closure after
    # it; the pin moves to the measured 303. R3602 (AC-PWC80):
    # tools/seller_price_cadence_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 307. R3603 (AC-PWC81):
    # tools/price_reaction_board.py, its fixed point lives inside
    # build_payload() and the landing is write_outputs(), so the closure sits
    # after that call; the pin moves to the measured 311. R3604 (AC-PWC82):
    # tools/seller_price_demand_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 315. R3605 (AC-PWC83):
    # tools/refund_reasons_board.py, same fixed-point loop, same closure after
    # it; the pin moves to the measured 319. R3606 (AC-PWC84):
    # tools/seller_refund_reasons_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 323. R3607 (AC-PWC85):
    # tools/watch_conversion_board.py, same fixed-point loop, same closure
    # after it; the pin moves to the measured 327. R3608 (AC-PWC86):
    # tools/watch_alerts_board.py, same fixed-point loop, same closure after
    # it; the pin moves to the measured 331. R3609 (AC-PWC87):
    # tools/city_face_report.py, which sizes its payload inside the same
    # fixed-point loop and lays the pair after it; the pin moves to the
    # measured 335.
    ("os-preview-writer-census",
     os.path.join("..", "os", "test_preview_writer_census.py"), 335),
    # R2814. tools/ugc_gate_report.py carries AC-UGR1..AC-UGR9 and renders the
    # face for the BLUEPRINT section-five death line (content safety not
    # connected means the door stays shut), yet the registry held ZERO AC-UGR*
    # tokens, so the gate was graded only by a --check nobody schedules.
    # AC-UGRB1..AC-UGRB11 were pinned in src/os/backlog.md BEFORE this suite.
    # Each of the nine shipped criteria is proved twice - green on a fresh real
    # collection, and RED under one named tamper - and all tampers run on
    # copies inside one private temp world, so the landed pair never moves.
    # Measured at R2814: the pre-registration control read exactly one red
    # (AC-UGRB11, this row absent) and 11/12 after the row landed.
    # R2852 correction: the suite really carries twelve criteria
    # (AC-UGRB0..AC-UGRB11), so the row said 11 while the suite ran 12 and its
    # own AC-UGRB11 asserted the wrong number - both sides now say twelve.
    # R3235: AC-UGRB12 (a moved line number stays green) and AC-UGRB13 (an
    # unnamed constructing file reddens) prove the AC-UGR8 regrade in both
    # directions, so the suite runs eighteen and the row says eighteen.
    # R3238: AC-UGRB18 buys the literal-getattr alias as a door and AC-UGRB19
    # keeps the boundary (a non-literal or defaulted getattr stays uncounted,
    # so the file set never accuses a file on an undecidable form) - twenty.
    # R3239: AC-UGRB20 degrades the reader to bare names and requires the new
    # AC-UGR12 to redden while AC-UGR8 stays green, proving the criterion the
    # face gained catches what the file-set criterion cannot - twenty-one.
    # R3240 adds three arms for the walk's REFUSING side: B21 a refused door the
    # face does not name reddens AC-UGR13 while AC-UGR8 stays green, B22 the same
    # door at a visible path reddens AC-UGR8 while AC-UGR13 stays green (the two
    # halves do not impersonate each other), B23 a data/ door is now READ and a
    # test_ door is named by the refused census; R3241 adds B24/B25 so an
    # unreadable source is graded as a defect with its own name - twenty-six.
    # R3242 adds B26/B27/B28: a vendor mention is counted and named but never a
    # door, refusal is by OWNERSHIP (ygo-poc left the skip set so a project-local
    # door is read now), and the printed mention count is graded - twenty-nine.
    # R3243 adds B29/B30/B31: the five remaining names stop being the final word
    # (a gate under our own toolchain/ is read once git tracks it, an untracked
    # sibling stays refused), the name rule survives as a NAMED fallback where
    # git cannot answer, and an unprinted owned path reddens AC-UGR15 rather than
    # AC-UGR13 - forty-one (R3244 added B32/B33/B34, R3245 added B35/B36, R3246
    # added B37/B38/B39: an unlisted file is refused inside a package directory
    # and still read beside one; R3247 adds B40/B41/B42: a RECORD that lists no
    # .py at all is counted and warned rather than silently reading its whole
    # .py tree as ours - forty-four; R3248 added B43/B44: the RECORD is read
    # where git answers and never takes the decision - forty-seven; R3249 adds
    # B45/B46: a vendor root with NO RECORD is counted and named instead of
    # printing nothing at all - fifty).
    # R3673: the declaration read fifty while the suite printed forty-seven
    # checks since its R3248/R3352 arms landed, which made the battery refuse
    # this family as an undeclared unit (47!=50). The declaration now equals
    # what the suite prints; the battery is the check that keeps it honest.
    ("os-ugc-gate-report",
     os.path.join("..", "os", "test_ugc_gate_report.py"), 47),
    # R2875. docs/status-export.json's latest_artifact follows the NEWEST preview
    # pair by mtime, so a fixture that re-renders a tracked pair moves the world
    # another suite measures - measured in the real tree at R2875 as
    # "AC-EXPW1 red on touch, PASS on restore". The choice was pinned in
    # src/os/backlog.md BEFORE this module: restore what you found (bytes AND
    # mtime), not "let the shard re-derive the face", because greening a face by
    # writing the document it measures cannot tell stale from fresh. The suite
    # EXECUTES that coupling in a private world (AC-TSNAP3) rather than
    # narrating it. Appended at the END of the list on purpose: a row inserted
    # mid-list would shift every later suite's shard, and the 27 unmeasured
    # deep shard-6 rows are tracked BY that mapping.
    ("os-tree-snapshot",
     os.path.join("..", "os", "test_tree_snapshot.py"), 6),
    # R2876: the lobby WebSocket report face printed eight readings and nothing
    # re-derived them (tech R2840 seed). Appended at the END for the same reason
    # as the row above: a mid-list insert shifts every later suite's shard.
    ("os-lobby-ws-report-face",
     os.path.join("..", "os", "test_lobby_ws_report.py"), 7),
    # R2877: tools/journey_demo.py walked the 19.9 CNY journey and its pass line
    # was read only by a human (tech R2840 seed b, AC-JDN1..AC-JDN6 pinned there
    # before this suite existed). Appended at the END so no later suite's shard
    # shifts; reading it also found two real defects in the walk's own guards,
    # both repaired at their birth sites rather than around them.
    ("os-journey-demo-face",
     os.path.join("..", "os", "test_journey_demo.py"), 6),
    # R2888: R2886 pinned the law that a leg with no closing `SHARD rc=` row is
    # not a family measurement, and every window since applied it by reading the
    # log by eye. tools/leg_audit.py turns that law into an exit code: it
    # re-derives every aggregate from the per-row lines and refuses the leg when
    # the closing row, the header and the rows disagree. AC-LGA1..AC-LGA6 were
    # pinned in src/os/backlog.md BEFORE the tool; its first two drafts were
    # refuted by their own arms (a pair-equals-pass-plus-fail law reddened 70
    # legitimate rows, then two shipped `suite=PASS 8/6` rows) and narrowed on
    # the record rather than by bending a criterion. R2913 added AC-LGA7..AC-LGA9
    # (the FAILED-LAUNCH class, its 89-row fixture, and this row's own count
    # derived from what the suite asserts) with those criteria pinned in
    # src/os/backlog.md in the same window as the edit. Appended at the END for the
    # same reason as every row above: a mid-list insert shifts each later suite's
    # shard, and the 27 unmeasured deep shard-6 rows are tracked by that mapping.
    # R2927: two killed legs (qa/non-os-sweep-R2924.log 110 rows and
    # ...-chunk3b.log 334 rows) sat in the backlog for three windows as an
    # undecided question, because neither answer was written down. Re-running
    # their 444 rows does not fit a window (R2912 measured 192.2s per 60 rows),
    # so the rows themselves became the granularity - but only through a
    # declaration bound to the leg's exact bytes, only for a leg with no closing
    # row, and never as an ADOPT: tools/leg_audit.py grows the class
    # ROW-GRANULAR with family=0 and a citable count. AC-LGR10..AC-LGR12 were
    # pinned in src/os/backlog.md BEFORE this edit; AC-LGR12 keeps a defective
    # live row (ledger-apimarket-reportjson, rc=0 pass=10 fail=1 suite=PASS) red,
    # so the declaration cannot launder a bad row. AC-LGA9 was moved to run LAST
    # in the suite, because it derives the criteria count from the arms above it
    # and appending arms above it silently undercounted them.
    ("os-leg-audit",
     os.path.join("..", "os", "test_leg_audit.py"), 12),
    # R2893: the two siblings that R2891 and R2892 built both waited on a live
    # family leg because the edit-race law forbids a registry edit while a leg of
    # family `os-` is in flight. That leg closed this window with
    # `SHARD rc=2 selected=286 executed=286 green=282 criteria=1930`, and both
    # rows are landed only now that no `os-` leg is running - the deferral is
    # discharged rather than forgotten. Neither row claims a family number of its
    # own: they guard the two tools that adjudicate legs (tools/leg_watch.py,
    # tools/leg_header_check.py), so a future window reads their verdicts through
    # the battery instead of trusting a hand reading. Appended at the END for the
    # same reason as every row above: a mid-list insert shifts each later suite's
    # shard, and the 27 unmeasured deep shard-6 rows are tracked by that mapping.
    ("os-leg-watch",
     os.path.join("..", "os", "test_leg_watch.py"), 6),
    ("os-leg-header-check",
     os.path.join("..", "os", "test_leg_header_check.py"), 6),
    # R2916: the tech seed R2747 measured that src/os/test_logs_toolkit.py had no
    # row at all, so its checks guarding every state.json surgery (fold, eol,
    # census, prune) were walked only when a human ran them - and its own pinned
    # archive filename went RED the moment the calendar left 2026-10 without any
    # leg noticing. The criteria AC-QREG1..AC-QREG6 were pinned in
    # state/queue/tech.md at R2747, before this edit. Appended at the END for the
    # same reason as every row above: a mid-list insert shifts each later
    # suite's shard, and the 27 unmeasured deep shard-6 rows are tracked by that
    # mapping.
    ("os-logs-toolkit",
     os.path.join("..", "os", "test_logs_toolkit.py"), 274),
    # R3612: the append face that ends the hand-written state.json surgery. The
    # nine rounds before it produced three self-inflicted carrier defects (an
    # indent-collapsing json.dump rewrite at R3604, a missing and then a
    # trailing comma at R3606, four-space rows at R3609), so the surgery now
    # derives the item indent from the document, adds exactly one comma, bumps
    # the tick in place, and re-parses and re-profiles before and after the
    # write. Criteria AC-LAP1..AC-LAP8 were pinned in src/os/backlog.md at
    # R3612, before the subcommand and this suite existed. Appended at the END
    # for the same reason as every row above: a mid-list insert shifts each
    # later suite's shard.
    ("os-logs-append",
     os.path.join("..", "os", "test_logs_append.py"), 20),
    # R2918: the census that answers "which registry rows can the battery
    # reader refute at run time" with a MEASURED list (readable / unparsed /
    # silent, pinned in src/os/registry_counter_census_pin.json) instead of the
    # carried number. Its own row is bound the way R2917 bound the one above:
    # --check refuses a class that drifted in either direction, and the fixture
    # world measures the extractor's own limit rather than assuming it away.
    # (AC-RCC1..AC-RCC4 pre-registered in src/os/backlog.md at R2918, before
    # the tool existed. AC-RCC5 added at R2920 so the suite DECLARES its
    # criteria in the dialect the battery reader compares - a bare checks leaf
    # left this row's count unrefuted for two rounds.) Appended at the END for
    # the same reason as every row above: a mid-list insert shifts each later
    # suite's shard.
    ("os-registry-counter-census",
     os.path.join("..", "os", "test_registry_counter_census.py"), 13),
    # R3098: 12 -> 13 for AC-RCC13 - the content-addressed cache and its six
    # arms (key = the file's sha256, not size+mtime; sealed table; named
    # refusals for a stale reader digest and a corrupted table).
    # R2928: the board carried "590 baselined non-tee evidence files: known debt
    # forever or re-encode to utf-8/LF?" for three windows. Measured before the
    # edit: qa_log --check refuses ALL 590 (a dialect test, not a usability
    # test), a plain utf-8 reader loses 151 of them, and 63 baselined names are
    # referenced by shipped code with 16 sha256 citations over qa/*.log - so a
    # byte rewrite would rewrite the objects those fingerprints name. The ruling
    # is a READ face (src/os/evidence_dialect.read_text), never a rewrite, and
    # this row pins it: seven writer families decode in one call, an undecodable
    # blob is refused by name, the reader is measured as the exact complement of
    # the naive reader on the same bytes, it never writes, and on the live
    # population refuse=0 with rescued == plain-unusable (151/151 at R2928).
    # AC-EVR1..AC-EVR5 were pinned in src/os/backlog.md before the code.
    ("os-evidence-read",
     os.path.join("..", "os", "test_evidence_read.py"), 5),
    # R2931: R2930 shipped the first real browser walk and it found a real
    # defect, but face_walk needs playwright (not stdlib) so no SUITES row could
    # grade it. The ruling is NOT to run a browser under the registry law, but
    # to move the two laws the walk depends on into pure functions -
    # page-relative link resolution (dead_targets) and the PNG signature check
    # (png_ok) - grade those here, and print the browser arm as a SKIP BY NAME
    # so an unrun arm can never read as a pass. Coverage boundary is stated in
    # the suite: static href attributes only, never a link a page's JS injects
    # at runtime. AC-FWS1..AC-FWS5 were pinned in src/os/backlog.md before the
    # code existed; the live arm reads 40 preview pages with dead=0, matching
    # the R2930 browser census.
    ("os-face-walk-static",
     os.path.join("..", "os", "test_face_walk_static.py"), 5),
    # R2932: the R2926 commit hook refuses STAGED evidence bytes only, so an
    # uncommitted shell-captured write still reaches disk. The closeout gate
    # runs the shipped census check over the working tree BEFORE the round is
    # closed and refuses on its `flags` face (a new non-tee file, or a baselined
    # file whose class moved) - the face that says "this round let a
    # non-healthy write reach the tree". `reader_refused` is PUBLISHED and stays
    # informational: it counts files baselined by name at freeze time, so
    # refusing on it would redden every closeout for history no round created.
    # The red control is a fixture world in which a new cmd-raw file is refused
    # BY NAME and removing it returns the gate to PASS.
    # R3093: the gate now also asks round-main and the registry census through
    # an OPT-IN root argument, so a round that skipped its dated labelled main
    # line, or edited a registry row without re-pinning, is refused at closeout
    # instead of only by its own suite. The default face (root=None) is
    # byte-identical to R2932, which is why the eleven shipped call sites keep
    # their meaning.
    # R3097: a fifth criterion (AC-CLG8) pins the per-face timings the verdict
    # publishes - diagnostic only, never on the PASS line - and the registry
    # census reading one suite source once with the same result (7 -> 8).
    # R3104: a sixth criterion (AC-CLG9) pins the matrix face refusing a root
    # whose registry it cannot address, and gives the R3103 refusal codes arms
    # in this suite instead of only in battery_followup (8 -> 9). R3109:
    # AC-CLG10 asks whether a deep PASS names the baseline it judged (9 -> 10);
    # R3219 added AC-CLG11..13, the replacement-ledger face (10 -> 13);
    # R3220 added AC-CLG14, the chain reading published but never gated (13 -> 14).
    # R3221 added AC-CLG15..16, the same counts as VALUES on the verdict (14 -> 16).
    # R3375 added AC-CGEF1..6, the CEO front door asked at closeout (16 -> 22).
    # R3622 added AC-CGEF7, the same row law reading a refusal that lands
    # before the front door as a named miss instead of an IndexError (22 -> 23).
    ("os-closeout-gate",
     os.path.join("..", "os", "test_closeout_gate.py"), 24),  # R3623: +AC-CGEF8
    # R2935: R2934 photographed the sandbox for the first time, but one pass is
    # a SNAPSHOT - it cannot tell "alive" from "painted cleanly this time". The
    # ruling is not to run a browser under the registry law but to move the LAW
    # of the repeatable proof into a pure function (compare_runs: one row per
    # drifting face, kinds missing/status/errors/ok, error SETS not orders) and
    # grade that, with the live two-pass arm printed as a SKIP BY NAME so an
    # unrun arm can never read as a pass. One row per face keeps
    # 'agreements + disagreements == faces' an identity the payload is checked
    # against. AC-LIVE1..AC-LIVE5 were pinned in src/os/backlog.md before the
    # code existed, in the same window (disclosed). AC-LIVE7 was pinned the
    # same way in R2983, before recorded_collisions existed. AC-LIVE11 was
    # pinned in R2987 before write_failure existed: the failure payload now
    # lands in the gitignored scratch file instead of the published product
    # path, whose byte count the CEO latest-artifact line quotes.
    ("os-live-proof",
     os.path.join("..", "os", "test_live_proof.py"), 13),
    # R3071: tools/platform_live_report.py renders the face that boots every
    # sandbox door over real sockets and grades it with AC-PLVR1..AC-PLVR9, yet
    # this registry held ZERO platform_live rows, so the face was graded only by
    # the round-opening [GATES] sweep and a regression could pass unseen. The
    # same probe found its criteria wearing AC-PLR ids that
    # src/os/patterns_label_readability.py has used since R2494, so one printed
    # id named two unrelated criteria; the driver was renamed to AC-PLVR (the
    # readability family keeps its history) and this row is the second half of
    # the repair. AC-PLVB1..AC-PLVB8 were pinned in src/os/backlog.md BEFORE this
    # suite existed. The only child process is the driver's own --check, which
    # is proved read-only by size+mtime around the call. Appended at the END for
    # the same reason as every row above: a mid-list insert shifts each later
    # suite's shard.
    ("os-platform-live-report",
     os.path.join("..", "os", "test_platform_live_report.py"), 8),
    # R3072: tools/ledger_business_report.py renders the P-47 item 2 ledger
    # face and carries its own AC-LBR9 sizes check, but a census of
    # src/os/test_*.py found NO suite naming that module: of the nine faces in
    # tools/face_sweep.py FACES this one and city-face have no battery row at
    # all (membership is touched only by test_value_domain's price check), so a
    # window could regress the face with no battery leg saying so. The suite
    # drives the shipped driver only (its read-only --check and one temp-dir
    # render); nothing here re-implements a ledger rule.
    ("os-ledger-business-report",
     os.path.join("..", "os", "test_ledger_business_report.py"), 8),
    # R3399: tools/market_hour_heatmap.py renders the market activity-by-time
    # face (api_market_hour_heatmap, live since R2165) onto one openable page.
    # The face itself is graded by test_apimarket_hourheatmap.py; this row
    # grades the PAGE - pinned key set, complete 7x24 grid, the three-view
    # identity, the standing compliance faces and a read-only --check.
    ("os-market-hour-heatmap",
     os.path.join("..", "os", "test_market_hour_heatmap.py"), 6),
    # R3400: tools/market_price_percentiles.py renders the market asking-price
    # distribution (api_market_price_percentiles, live since R2160 with
    # AC-MPP1..8) onto one openable page. The face is graded by
    # test_apimarket_pricepercentiles.py; this row grades the PAGE - pinned
    # payload keys, provenance against the face's own reading, the ladder
    # order, the bucket identity, the compliance faces and a read-only --check.
    ("os-market-price-percentiles",
     os.path.join("..", "os", "test_market_price_percentiles.py"), 6),
    # R3401: tools/seller_quality_scorecard.py renders the seller reputation
    # scorecard (api_seller_quality, graded by test_apimarket_sellerquality)
    # onto one openable page. This row grades the PAGE - pinned payload keys,
    # provenance against the face's own reading, the star-shape identity, the
    # row order plus the weakest-live callout, the compliance faces and a
    # read-only --check.
    ("os-seller-quality-scorecard",
     os.path.join("..", "os", "test_seller_quality_scorecard.py"), 6),
    # R3402: tools/category_refund_months.py renders the category x month
    # refund timeline (api_category_refund_months had ZERO readers in tools/
    # and preview/) with its own --check (AC-CRF1..6). The suite grades the
    # page, not the face.
    ("os-category-refund-months",
     os.path.join("..", "os", "test_category_refund_months.py"), 6),
    # R3403: tools/listing_position_board.py renders the category
    # competitive-standing board (api_listing_position had ZERO readers in
    # tools/ and preview/ - one docstring sentence names it and reads
    # nothing), enumerating ids through the shipped api_board() face and
    # printing the bucket slice it is handed. The suite grades the page, not
    # the face.
    ("os-listing-position-board",
     os.path.join("..", "os", "test_listing_position_board.py"), 6),
    # R3404: tools/similar_listing_board.py renders the similar-listing
    # neighbour board (api_similar_listings had ZERO readers in tools/ and
    # preview/), enumerating ids and titles through the shipped api_board()
    # face and printing the neighbour envelopes it is handed. The suite grades
    # the page, not the face, and reads each neighbour's own bucket through
    # api_listing_position because the neighbour rows carry no category.
    ("os-similar-listing-board",
     os.path.join("..", "os", "test_similar_listing_board.py"), 6),
    # R3405: tools/repeat_purchase_board.py renders the repeat-purchase
    # retention face (api_repeat_purchase, AC-RPT1..8) onto one page. The face
    # had zero readers across tools/ and preview/, so the marketplace's most
    # load-bearing health question - does the same resident come back - could
    # not be opened by anyone. The suite grades the page, not the face, and
    # re-reads the market scope plus one scope per seller enumerated from
    # api_board() instead of typing a fixture.
    ("os-repeat-purchase-board",
     os.path.join("..", "os", "test_repeat_purchase_board.py"), 6),
    # R3406: tools/buyer_rating_pattern_board.py renders the buyer star-giving
    # tendency face (api_buyer_rating_pattern, AC-BRP1..8) onto one page. The
    # face had zero readers across tools/ and preview/, so the buyer-side
    # question - is this resident consistently harsh or generous, is it
    # stricter than the market, how did its stars spread - could not be opened
    # by anyone. The suite grades the page, not the face, and re-reads one
    # envelope per buyer enumerated from api_board() and api_ratings() instead
    # of typing a fixture.
    ("os-buyer-rating-pattern-board",
     os.path.join("..", "os", "test_buyer_rating_pattern_board.py"), 6),
    # R3407: tools/refund_reasons_board.py renders api_refund_reasons - the
    # free-text reason the refund table has always stored but no face ever
    # aggregated - onto one openable page. The R3407 reader census measured
    # zero hits for that face under tools/ and preview/ before this row
    # existed, so the after-sales question (is this refund load a quality
    # problem, a description mismatch or noise) had no door. The suite grades
    # the page: it re-reads the shipped face over its own throwaway demo world
    # instead of typing a fixture, and pins the bucket, money, split, share,
    # average and named-reason identities.
    ("os-refund-reasons-board",
     os.path.join("..", "os", "test_refund_reasons_board.py"), 6),
    # R3408: tools/market_daily_board.py renders api_market_daily - the daily
    # calendar settlement sheet, the one time axis the market never exposed as
    # a page - onto one openable face. The R3408 census re-measured the six
    # candidate faces the R3407 board named and counted zero readers under
    # tools/ and preview/ for every one of them, api_market_daily included, so
    # "what did the market do on one day, and which day was the busiest" had no
    # door. The suite grades the page: it re-reads the shipped face over its own
    # throwaway demo world instead of typing a fixture, and pins the continuity,
    # column-sum, per-row net, zero-row, active-average and extremes
    # identities.
    ("os-market-daily-board",
     os.path.join("..", "os", "test_market_daily_board.py"), 6),
    # R3409: tools/seller_concentration_board.py renders api_seller_concentration
    # - how many residents the net revenue hangs on, the Herfindahl weight, the
    # ladder head and the Pareto count - onto one openable page. The R3409
    # reader re-measure over the five faces the R3408 board named counted zero
    # readers under tools/ and preview/ for every one of them, and three of them
    # read empty on the shipped demo world (revision_count=0, gap_count=0), so
    # only this non-empty face was taken. The suite grades the page: it
    # re-reads the shipped face over its own throwaway demo world instead of
    # typing a fixture, and pins the row-sum, zero-weight buyer, share,
    # cumulative, Herfindahl, Pareto and ladder-order identities.
    ("os-seller-concentration-board",
     os.path.join("..", "os", "test_seller_concentration_board.py"), 6),
    # R3410: api_revenue_months carried its own AC-REVM suite and a zero-reader
    # git grep under tools/ and preview/. The page shows the month-by-month
    # money and the developer/platform split, so a refund-only month can read a
    # negative net. The suite re-reads the shipped face over its own throwaway
    # demo world (never a typed fixture) and pins the five lifetime sum
    # identities, the per-row net and share splits, month order, the
    # un-clamped negative row and the explicit empty-month render.
    ("os-seller-revenue-board",
     os.path.join("..", "os", "test_seller_revenue_board.py"), 6),
    # R3411: api_seller_ledger carried its own AC-AMLG suite and a zero-reader
    # git grep under tools/ and preview/. The page shows the live balance and
    # the per-entry ledger behind it, so a debit-heavy account can honestly read
    # a negative net. The suite re-reads the shipped face over its own throwaway
    # demo world (never a typed fixture) and pins entry_count, the credit and
    # debit totals, net, non-negative amounts, direction, newest-first order, the
    # un-clamped negative net and the explicit empty-statement render.
    ("os-seller-ledger-board",
     os.path.join("..", "os", "test_seller_ledger_board.py"), 6),
    # R3412: api_refund_exposure carried its own AC-RPX suite and a zero-reader
    # git grep under tools/ and preview/. The page shows the liability standing
    # against each seller's balance, so the operator's "who would break a refund
    # today" question gets a row instead of a shell session. The suite re-reads
    # the shipped face over its own throwaway demo world (never a typed fixture)
    # and pins seller_count, the liability and shortfall sums, at_risk_count,
    # the shortfall law, covered, row order, the explicit zero-risk sentence and
    # the in-memory shortfall probe.
    ("os-refund-exposure-board",
     os.path.join("..", "os", "test_refund_exposure_board.py"), 6),
    # R3413: tools/buyer_cohort_board.py renders the monthly buyer cohort (new
    # versus returning) that shipped with AC-MBC1..8 but answered zero readers
    # under tools/ and preview/. The page shows, month by month, how much of the
    # paid business came from first timers and how much from residents who came
    # back, so the operator's monthly cohort question gets a row instead of a
    # shell session. The suite re-reads the shipped face over its own throwaway
    # demo world (never a typed fixture) and pins both partitions, the per-buyer
    # average, the envelope sums, month order and shape, first/last month, the
    # explicit zero-returning sentence and the in-memory empty probe.
    ("os-buyer-cohort-board",
     os.path.join("..", "os", "test_buyer_cohort_board.py"), 6),
    # R3414: the seller side of the same monthly cohort question - how many of
    # the sellers putting supply on the shelf this month are first timers and
    # how many came back. api_market_seller_cohort shipped with AC-MSC1..8 but
    # had zero readers under tools/ and preview/, so the page prints the
    # shipped envelope verbatim and the suite re-reads the face over its own
    # throwaway demo world, pinning both partitions, the relisting subset, the
    # per-seller average, envelope sums, month order and shape, first/last
    # month, the explicit zero-returning sentence and the empty probe.
    ("os-seller-cohort-board",
     os.path.join("..", "os", "test_seller_cohort_board.py"), 6),
    # R3415: tools/buyer_ledger_board.py renders one wallet statement per
    # buyer. api_buyer_ledger shipped with AC-AMLGB1..8 but had zero
    # readers under tools/ and preview/, so the page prints the shipped
    # envelope verbatim and the suite re-reads the face over its own
    # throwaway demo world, pinning entry count, credit and debit totals,
    # the net and balance seam, newest-first order, explicit empty memos,
    # marked refund credits, the explicit empty statement and the probe.
    ("os-buyer-ledger-board",
     os.path.join("..", "os", "test_buyer_ledger_board.py"), 6),
    # R3416: tools/buyer_months_board.py renders the buyer monthly spend face
    # and its suite grades the month identities, the shipped envelopes, the
    # refund month minus sign, the empty probe and the wiring.
    ("os-buyer-months-board",
     os.path.join("..", "os", "test_buyer_months_board.py"), 6),
    # R3417: tools/buyer_refund_months_board.py renders one monthly refund
    # statement per buyer. api_buyer_refund_months shipped with AC-BRM1..8 but
    # had zero readers under tools/ and preview/, so the page prints the
    # shipped envelope verbatim and the suite re-reads the face over its own
    # throwaway demo world, pinning the booking law, the contiguous month
    # grid, the two-leg split, the running accumulator, the pooled average,
    # the distinct counts, the seven law sentences, the explicit empty line
    # and the wiring.
    ("os-buyer-refund-months-board",
     os.path.join("..", "os", "test_buyer_refund_months_board.py"), 6),
    # R3418: tools/purchase_dossier_board.py renders one whole-purchase dossier
    # per purchase. api_purchase_dossier shipped with AC-AMPD1..8 but had zero
    # readers under tools/ and preview/, so the page prints the shipped
    # envelope verbatim and the suite re-reads the face over its own throwaway
    # demo world, pinning the two-leg split, the refund block, the recomputed
    # ticket state, the party seam, the pure-read law, the honest nested
    # absences, the seven law sentences and the wiring.
    ("os-purchase-dossier-board",
     os.path.join("..", "os", "test_purchase_dossier_board.py"), 6),
    # R3419: tools/refund_propensity_board.py renders one refund-propensity
    # reading per buyer beside the market baseline. api_buyer_refund_propensity
    # shipped with AC-RFP1..8 but had zero readers under tools/ and preview/,
    # so the page prints the shipped envelope verbatim, marks the bar as a
    # width with the market marker, and the suite re-reads the face over its
    # own throwaway demo world.
    ("os-refund-propensity-board",
     os.path.join("..", "os", "test_refund_propensity_board.py"), 6),
    # R3420: tools/listing_velocity_board.py renders the shelf-to-sale velocity
    # reading as one market table plus one scoped line per seller.
    # api_listing_velocity shipped with AC-LV1..8 but had zero readers under
    # tools/ and preview/, so the page prints the shipped envelope verbatim,
    # marks an unsold shelf with the dash instead of a zero, and the suite
    # re-reads the face over its own throwaway demo world.
    ("os-listing-velocity-board",
     os.path.join("..", "os", "test_listing_velocity_board.py"), 6),
    # R3421: tools/seller_refund_months_board.py renders the seller-side monthly
    # refund reading as one section per seller with a month grid, keeping the
    # developer and platform legs apart and printing a zero-gross month's rate
    # as the dash. api_seller_refund_months shipped with AC-SRFM1..8 but had
    # zero readers under tools/ and preview/, so the page prints the shipped
    # envelope verbatim and the suite re-reads the face over its own throwaway
    # demo world.
    ("os-seller-refund-months-board",
     os.path.join("..", "os", "test_seller_refund_months_board.py"), 6),
    # R3425: tools/reply_latency_board.py renders the shipped rating reply
    # latency envelope (the market scope plus one section per seller) with the
    # portion of ratings still owed and the waiting time of the ones already
    # answered; the face had zero readers under tools/ and preview/, so the
    # page prints the shipped envelope verbatim and the suite re-reads the face
    # over its own throwaway demo world.
    ("os-reply-latency-board",
     os.path.join("..", "os", "test_reply_latency_board.py"), 6),
    # R3427: tools/seller_rating_months_board.py renders the shipped seller
    # monthly rating envelope (the market scope plus one section per seller)
    # with the five bucket histogram and the reply coverage on the month axis;
    # the face had zero readers under tools/ and preview/, so the page prints
    # the shipped envelope verbatim and the suite re-reads the face over its
    # own throwaway demo world.
    ("os-seller-rating-months-board",
     os.path.join("..", "os", "test_seller_rating_months_board.py"), 6),
    # R3428: tools/buyer_concentration_board.py renders the shipped buyer
    # concentration envelope (one block per buyer, two axes with share,
    # cumulative share, top1, top3, herfindahl and the pareto count) which had
    # zero readers under tools/ and preview/; the page prints the shipped
    # envelope verbatim and the suite re-reads the face over its own throwaway
    # demo world.
    ("os-buyer-concentration-board",
     os.path.join("..", "os", "test_buyer_concentration_board.py"), 6),
    # R3429: tools/seller_repeat_months_board.py renders the shipped seller
    # monthly returning-buyer envelope (one section per seller on a contiguous
    # month grid, newcomer versus regular buyers and gross) which had zero
    # readers under tools/ and preview/; the page prints the shipped envelope
    # verbatim and the suite re-reads the face over its own throwaway world.
    ("os-seller-repeat-months-board",
     os.path.join("..", "os", "test_seller_repeat_months_board.py"), 6),
    # R3430: tools/buyer_profile_board.py renders the shipped resident account
    # envelope (one market row plus one statement card per buyer: purchases,
    # refunds, gross, refunded, net, the developer/platform pool split and the
    # rating aggregates) which had zero readers under tools/ and preview/; the
    # page prints the shipped envelope verbatim and the suite re-reads the face
    # over its own throwaway demo world.
    ("os-buyer-profile-board",
     os.path.join("..", "os", "test_buyer_profile_board.py"), 6),
    # R3437: tools/price_reaction_board.py renders the buyer price-reaction
    # face (api_buyer_price_reaction, AC-BPR1..8) which had zero readers under
    # tools/, preview/ and the report collector; the page prints one section
    # per buyer - the three direction buckets with their watch/funnel/convert
    # counters, the rate, the delta sum and both extremes - plus a market card
    # that adds those columns and says so, and the suite re-reads the face over
    # its own throwaway world.
    ("os-price-reaction-board",
     os.path.join("..", "os", "test_price_reaction_board.py"), 6),
    # R3438: tools/listing_view_board.py renders the shelf detail face
    # (api_view, 28-key envelope) which had zero readers under tools/,
    # preview/ and src/os; the page prints one section per shelf - price
    # against base price, the three revision families with their stamps,
    # purchases, ratings, refunds, net purchases and the delist state - plus a
    # market strip that sums the printed envelopes and says so, and the suite
    # re-reads the face over its own throwaway world.
    ("os-listing-view-board",
     os.path.join("..", "os", "test_listing_view_board.py"), 6),
    # R3439: tools/category_price_months_board.py renders the per-category
    # monthly asking-price band (api_category_price_months, AC-CPM1..8) which
    # had zero readers under tools/, preview/ and src/os; the page prints one
    # marked section per UTC month - live count, quartiles, median, its
    # month-over-month change and one row per category bucket with a position
    # bar - and the suite re-reads the face over its own throwaway world.
    ("os-category-price-months-board",
     os.path.join("..", "os", "test_category_price_months_board.py"), 6),
    # R3440: tools/refund_latency_board.py renders the market refund latency
    # distribution (api_refund_latency, AC-RFLT1..8) which no page under tools/
    # or preview/ ever called; the page prints the six-band partition, the five
    # aggregates over refunded rows only, the two named crossings and the
    # contiguous monthly leg - and the suite re-reads the face over its own
    # throwaway world.
    ("os-refund-latency-board",
     os.path.join("..", "os", "test_refund_latency_board.py"), 6),
    # R3441: tools/category_velocity_months_board.py renders the per-category
    # monthly net sell-through velocity (api_category_velocity_months,
    # AC-CVMT1..8) which had zero readers under tools/, preview/ and src/os;
    # the page prints one marked section per UTC sale month - the sale and
    # listing counts, the four duration aggregates, the peak month and the
    # whole-history benchmark - plus one row per category bucket, and the
    # suite re-reads the face over its own throwaway world.
    ("os-category-velocity-months-board",
     os.path.join("..", "os", "test_category_velocity_months_board.py"), 6),
    # R3442: tools/seller_price_cadence_board.py renders the monthly repricing
    # cadence (api_seller_price_cadence_months, AC-SPC1..8) which had zero
    # readers under tools/, preview/ and src/os; the page prints the market
    # envelope plus one scoped envelope per published seller - the revision
    # counts, the up/down split, the pooled average step, the peak month and
    # the contiguous month grid - and the suite re-reads the face over its own
    # throwaway world whose repricing rows are made through the shipped doors.
    ("os-seller-price-cadence-board",
     os.path.join("..", "os", "test_seller_price_cadence_board.py"), 6),
    # R3444: tools/seller_price_demand_board.py renders the monthly repricing
    # response to demand (api_seller_price_demand_months, AC-SPD1..8) which had
    # zero readers under tools/, preview/ and src/os; the page joins the
    # revision, watch, unwatch and question legs on one month grid - the
    # up/down split, the signed watch delta, the demand and response months,
    # the response rate and the market benchmark - and the suite re-reads the
    # face over its own throwaway world whose rows are made through the
    # shipped doors under its own pinned clock.
    ("os-seller-price-demand-board",
     os.path.join("..", "os", "test_seller_price_demand_board.py"), 6),
    # R3445: tools/seller_reply_months_board.py renders the monthly rating
    # reply cadence (api_seller_reply_months, AC-SRM1..8) which had zero
    # readers under tools/, preview/ and src/os; the page carries the
    # same-month and backlog split, the contiguous month grid with its honest
    # zero rows, the per-month fastest/mean/slowest latencies, the monotone
    # accumulator, the earliest peak and the market benchmark every seller
    # scope carries, and the suite re-reads the face over its own throwaway
    # world whose rows are made through the shipped purchase, rate and reply
    # doors under its own pinned clock.
    ("os-seller-reply-months-board",
     os.path.join("..", "os", "test_seller_reply_months_board.py"), 6),
    # R3446: tools/buyer_gap_board.py renders the buyer repurchase rhythm
    # (api_buyer_gap_months, AC-BGM1..8), which had zero readers under tools/,
    # preview/ and src/os. The page prints one card per buyer with the activity
    # months, the gap count, the dormant total, the average/median/max gap, the
    # longest pair, the trailing dormancy and one row per gap, and the suite
    # re-reads every buyer scope over its own throwaway world whose rows are
    # made through the shipped purchase door under its own pinned clock.
    ("os-buyer-gap-board",
     os.path.join("..", "os", "test_buyer_gap_board.py"), 6),
    # R3447: tools/buyer_watch_months_board.py renders the buyer-side monthly
    # watch flow (api_buyer_watch_months, AC-BWM1..8) which had zero readers
    # under tools/, preview/ and src/os; the page prints one card per buyer with
    # the month grid, the per-row net, the running live count, the conversion
    # booked in the watch month and the busiest and converted months, and the
    # suite re-reads every buyer scope over its own throwaway world whose rows
    # are made through the shipped watch, unwatch and purchase doors under its
    # own pinned clock.
    ("os-buyer-watch-months-board",
     os.path.join("..", "os", "test_buyer_watch_months_board.py"), 6),
    # R3448: tools/seller_answer_months_board.py renders the seller's monthly
    # pre-purchase Q&A answer cadence (api_seller_answer_months, AC-SAM1..8)
    # which had zero readers under tools/, preview/ and src/os; the page prints
    # per-seller month grids with the backlog/same-month split, the running
    # lifetime count and the per-month latency band, and the suite re-reads the
    # shipped face over its own throwaway world whose rows are made through the
    # shipped ask_question and answer_question doors under its own pinned clock.
    ("os-seller-answer-months-board",
     os.path.join("..", "os", "test_seller_answer_months_board.py"), 6),
    # R3449: tools/buyer_answer_wait_board.py renders the buyer's monthly
    # answer wait (api_buyer_answer_wait, AC-BAW1..8) which had zero readers
    # under tools/, preview/ and src/os; the page prints per-buyer month grids
    # with the backlog/same-month split, the running lifetime count, the
    # per-month latency band and the asked-side envelope, and the suite
    # re-reads the shipped face over its own throwaway world whose rows are made
    # through the shipped ask_question and answer_question doors under its own
    # pinned clock.
    ("os-buyer-answer-wait-board",
     os.path.join("..", "os", "test_buyer_answer_wait_board.py"), 6),
    # R3450: tools/category_watch_months_board.py renders the market's watch
    # flow BY CATEGORY on a monthly axis (api_category_watch_months, AC-CWM1..8)
    # which had zero readers under tools/, preview/ and src/os; the page prints
    # one marked card per month with a cell table ordered by category and the
    # uncategorized bucket last, a market KPI strip and a category total table
    # derived only from the face's own cells, and the suite re-reads the
    # shipped face over its own throwaway world whose listings, watches and
    # unwatches are all made through the shipped publish, watch and unwatch
    # doors under its own pinned clock.
    ("os-category-watch-months-board",
     os.path.join("..", "os", "test_category_watch_months_board.py"), 6),
    # R3451: tools/category_question_months_board.py renders the market's
    # pre-sale pressure BY CATEGORY on a monthly axis
    # (api_category_question_months, AC-CQM1..8) which had zero readers under
    # tools/, preview/ and src/os; the page prints one marked card per month
    # with a cell table ordered by category and the uncategorized bucket last,
    # a market KPI strip and a category total table derived only from the
    # face's own cells, and the suite re-reads the shipped face over its own
    # throwaway world whose listings, questions and answers are all made
    # through the shipped publish, ask and answer doors under its own pinned
    # clock.
    ("os-category-question-months-board",
     os.path.join("..", "os", "test_category_question_months_board.py"), 6),
    # R3452: tools/market_relist_months_board.py renders the market's monthly
    # retirement and return timeline (api_market_relist_months, AC-MRM1..8)
    # which had zero readers under tools/, preview/ and src/os; the page prints
    # the market KPI strip plus one contiguous month table whose per-row net,
    # same-month flow ratio, running accumulators and peaks come from the face,
    # and the suite re-reads the shipped face over its own throwaway world
    # whose delistings and re-listings are all made through the shipped delist
    # and relist doors under its own pinned clock.
    ("os-market-relist-months-board",
     os.path.join("..", "os", "test_market_relist_months_board.py"), 6),
    # R3453: tools/market_provider_months_board.py renders the market's monthly
    # real-name timeline (api_market_provider_months, AC-PIM1..8) which had
    # zero readers under tools/, preview/ and src/os; the page prints the
    # market KPI strip plus one contiguous month table whose per-row event
    # split, redeclaration rate, distinct-account bound, state badge and
    # running accumulator come from the face, and the suite re-reads the
    # shipped face over its own throwaway world whose registrations and
    # revisions are all made through the shipped register_provider and
    # revise_provider doors under its own pinned clock.
    ("os-market-provider-months-board",
     os.path.join("..", "os", "test_market_provider_months_board.py"), 6),
    # R3454: tools/watch_category_mix_board.py renders the buyer watch-intent
    # category mix (api_buyer_watch_category_mix, AC-BWCM1..8) which had zero
    # readers under tools/, preview/ and src/os; the page prints the market
    # baseline plus one card per buyer scope whose bucket counts, purchased and
    # delisted splits, seller axis, share, cumulative share, herfindahl and
    # integer pareto count come from the face, and the suite re-reads every
    # buyer scope over its own throwaway world whose watches, unwatches,
    # purchases and delistings are all made through the shipped doors under
    # its own pinned clock.
    ("os-watch-category-mix-board",
     os.path.join("..", "os", "test_watch_category_mix_board.py"), 6),
    # R3457: tools/provider_identity_board.py renders the per-developer
    # real-name disclosure face (api_provider_identity, AC-AMPI3) which had
    # zero readers under tools/, preview/ and src/os; the page prints the
    # market disclosure strip plus one card per shelf-owning developer with
    # the registration badge, the published name, the unified social credit
    # code, the registration stamp and the shelf counts, and the suite
    # re-reads every developer over its own throwaway world whose
    # registrations, shelves and identity revision are all made through the
    # shipped issue_key, publish_api, register_provider and revise_provider
    # doors under its own pinned clock.
    ("os-provider-identity-board",
     os.path.join("..", "os", "test_provider_identity_board.py"), 6),
    # R3456: tools/answer_revision_board.py renders the per-answer revision
    # chain (api_answer_history, AC-AMAW1..8) which had zero readers under
    # tools/, preview/ and src/os; the page prints the market revision totals
    # plus one card per answer with its base wording, effective wording, revert
    # and retired badges and the append-only revision chain, and the suite
    # re-reads every answer over its own throwaway world whose questions,
    # answers, revisions and retirement are all made through the shipped doors
    # under its own pinned clock.
    ("os-answer-revision-board",
     os.path.join("..", "os", "test_answer_revision_board.py"), 6),
    # R3455: tools/category_history_board.py renders the per-listing category
    # movement chain (api_category_history, AC-AMCG1..8) which had zero readers
    # under tools/, preview/ and src/os; the page prints one card per shelf with
    # its base declaration, effective bucket, append-only revision chain and
    # delisted badge, plus the market bucket ledger whose base + gained - lost =
    # current conservation holds on every world, and the suite re-reads every
    # shelf over its own throwaway world whose re-filings are all made through
    # the shipped publish and revise_category doors under its own pinned clock.
    ("os-category-history-board",
     os.path.join("..", "os", "test_category_history_board.py"), 6),
    # R3443: tools/ticket_size_board.py renders the achieved ticket size
    # (api_market_ticket_size and api_market_ticket_size_months, AC-MTM1..8)
    # which had zero readers under tools/, preview/ and src/os; the page prints
    # both refund conventions for the market, one scope per published seller and
    # the monthly grid with its running accumulator, and the suite re-reads the
    # shipped faces over its own throwaway world.
    ("os-ticket-size-board",
     os.path.join("..", "os", "test_ticket_size_board.py"), 6),
    # R3436: tools/watch_conversion_board.py renders the watch-to-purchase
    # funnel (api_watch_conversion, AC-WCV1..8) which had zero readers under
    # tools/, preview/ and the report collector; the page prints the market
    # envelope plus one scoped envelope per seller - conversion rate, the two
    # exclusion counters, the four latency fields and the watch-side category
    # rows - and the suite re-reads the face over its own throwaway world.
    ("os-watch-conversion-board",
     os.path.join("..", "os", "test_watch_conversion_board.py"), 6),
    # R3435: tools/library_board.py renders the buyer purchase library
    # (api_library, AC-AML1..8) which had zero readers under tools/ and
    # preview/; the page prints the shipped envelope verbatim - one row per
    # purchase with the charged price, the two split legs, the live asking
    # price, the refund stamps, the retirement stamp and this buyer's own
    # stars - and the suite re-reads the face over its own throwaway world.
    ("os-library-board",
     os.path.join("..", "os", "test_library_board.py"), 6),
    # R3431: tools/seller_reviews_board.py renders the shipped seller review
    # status envelope (one summary row and one section per seller: the current
    # review cycle, the verdict, the refusal reason and the resubmit count per
    # listing) which had zero readers under tools/ and preview/; the page prints
    # the shipped envelope verbatim and the suite re-reads the face over its own
    # throwaway demo world.
    ("os-seller-reviews-board",
     os.path.join("..", "os", "test_seller_reviews_board.py"), 6),
    # R3432: tools/seller_supply_board.py renders the shipped seller shelf
    # rollup envelope (one summary row and one card per seller: live/retired,
    # tracked/unlimited, sold out, low stock, the two supply totals, sold units
    # and the restock totals per shelf) which had zero readers under tools/ and
    # preview/; the page prints the shipped envelope verbatim and the suite
    # re-reads the face over its own throwaway world.
    ("os-seller-supply-board",
     os.path.join("..", "os", "test_seller_supply_board.py"), 6),
    # R3433: tools/seller_todo_board.py renders the shipped seller duty queue
    # envelope (one summary row and one card per seller: the four families
    # rating/question/claim_open/claim_disputed, their totals, the distinct
    # listing count and the oldest debt with its kind) which had zero readers
    # under tools/ and preview/; the page prints the shipped envelope verbatim
    # and the suite re-reads the face over its own throwaway demo world.
    ("os-seller-todo-board",
     os.path.join("..", "os", "test_seller_todo_board.py"), 6),
    # R3434: tools/watch_alerts_board.py renders the buyer watch alert feed
    # (api_watch_alerts, AC-WAL1..5) which had zero readers under tools/ and
    # preview/; the page prints the shipped envelope verbatim - four kinds, the
    # pinned severity, the delta and the honest empty buyer - and the suite
    # re-reads the face over its own throwaway demo world.
    ("os-watch-alerts-board",
     os.path.join("..", "os", "test_watch_alerts_board.py"), 6),
    # R3424: tools/seller_refund_reasons_board.py renders the seller-side refund
    # cause envelope (the market scope plus one section per seller) with the
    # market refund rate and this seller's share of the market refunded total as
    # the benchmarks the face already ships. The suite re-reads the face over
    # its own throwaway demo world and grades the page, not the face.
    ("os-seller-refund-reasons-board",
     os.path.join("..", "os", "test_seller_refund_reasons_board.py"), 6),
    # R3422: tools/public_listings_board.py renders the shipped public shelf
    # face (api_public_listings, AC-AMPI4) which had zero readers under tools/
    # and preview/; the page prints the shipped envelope verbatim and the suite
    # re-reads the face over its own throwaway demo world.
    ("os-public-listings-board",
     os.path.join("..", "os", "test_public_listings_board.py"), 6),
    # R3423: tools/search_board.py renders the shipped market discovery face
    # (api_search, AC-AMSQ/AMPG/AMSR/AMAV) which had zero readers under
    # tools/ and preview/, as eight real calls side by side - keyword, price
    # band, sort, paging, seller, availability and an empty result - so the
    # effect of every discovery axis is visible on one page; the suite
    # re-issues each drill against the face over its own throwaway world.
    ("os-search-board",
     os.path.join("..", "os", "test_search_board.py"), 6),

    # R3073: tools/city_face_report.py renders the P-47 item-1 city face and
    # carries its own --check (AC-CFY1..8), but this registry had no row naming
    # it, so the face was graded only by the fail-soft [GATES] sweep - the
    # second of the two faces the R3072 census named. The suite drives the
    # shipped driver only (its read-only --check, three private-copy arms and
    # one temp-dir render); nothing here re-implements a city rule, and no new
    # re-render entry point is created: the driver's own fingerprint compare is
    # the only freshness proof this face has, which is why it is pinned here.
    ("os-city-face-report",
     os.path.join("..", "os", "test_city_face_report.py"), 7),
    # R3102: R3101 refused a windowed drift scan on a LAW argument ("skipping
    # old files turns drift detection into sampling") without a number behind
    # it. This row pins the instrument that turns that into a reading: git
    # history says 71 of 4,122 tracked evidence files were modified after being
    # added (109 events, 73 commits), the recursive basename face is clean
    # (4,125 files, 0 duplicates), a stat-only pass costs 9.6-39.2ms against
    # ~712-780ms to read, and a same-length rewrite whose mtime_ns is restored
    # reads as UNCHANGED - so the fingerprint stays an instrument and never
    # replaces the whole-corpus read. Arm b pins that blind spot as a law so a
    # later round cannot quietly adopt the sampling law; arm d proves the git
    # face on a private repo and refuses a world without one BY NAME.
    # AC-CRA1 (six arms, ONE criterion) was pinned in src/os/backlog.md BEFORE
    # the tool existed.
    ("os-corpus-rewrite-audit",
     os.path.join("..", "os", "test_corpus_rewrite_audit.py"), 1),
    # R3110: the repo-root heartbeat row gets its one birth site. Measured
    # before the guard existed: 43 shipped .py files name heartbeat.txt, 41
    # write-shaped, 39 with no tick guard, and 40 of the last 60 shipped
    # versions would FLAG under the only reader's rule. AC-HB1 (seven arms, ONE
    # criterion) was pinned in src/os/backlog.md BEFORE the module existed.
    ("os-heartbeat",
     os.path.join("..", "os", "test_heartbeat.py"), 1),
    # R3114: the published heartbeat block gets its one live consumer. Measured
    # before the card existed: 22 shipped readers of the block key, all writer,
    # checker or test, and the CEO card's validated key tuple did not name the
    # block - so a FLAG verdict was published and never rendered. AC-FDC1 (six
    # arms, ONE criterion) was pinned in src/os/backlog.md BEFORE the card.
    ("frontdoor-heartbeat-card",
     os.path.join("test_frontdoor_heartbeat_card.py"), 1),
    # R3461: the door answered exactly two paths and every one of the 103
    # shipped preview/*.html faces answered 404, so the "one openable URL"
    # door could not reach a single deliverable page. The shelf is now served
    # from the same door under /preview/. AC-FDPV1 (six arms, ONE criterion)
    # was pinned in src/os/backlog.md in the landing window.
    # R3462: the same door answered 501 to every HEAD probe and cached the
    # rebuilt preview faces, so AC-FDPV2 (six arms) pins its manners too.
    # R3463: Range was ignored outright, so a 55KB face could not be resumed
    # or fetched in slices and concurrency was never pinned - AC-FDPV3.
    # R3465: every answer was the full identity body with no Content-Encoding
    # or Vary, and If-Match/If-Unmodified-Since were dropped, so AC-FDPV5 pins
    # the coding negotiation and AC-FDPV6 the write preconditions. R3466 then
    # measured zero policy headers on every answer, so AC-FDPV7 pins the
    # security headers and the content policy the shipped pages ride under.
    # R3467: no answer named who may read it or which capabilities it refuses,
    # and the Server header handed out the interpreter version - AC-FDPV8.
    # R3468: every verb other than GET/HEAD fell through to the stock 501 page,
    # the one answer on this door with no policy at all - AC-FDPV9.
    # R3469: the root, the health face and the bare shelf compared the whole
    # request target, so a share link carrying a query answered 404 there and
    # 200 on the next route - AC-FDPV10.
    # R3471: the door never read the Host field, so a message with no Host,
    # two Hosts, or an invalid value was answered 200 like any other - the
    # 400 duty of RFC 9112 sec.3.2 had no exit on this door - AC-FDPV12.
    # R3472: a two-word request line was answered as HTTP/0.9 with no
    # status line and no policy, an obs-fold and an illegal field
    # name were accepted, and conflicting Content-Length values
    # answered 200 - AC-FDPV13.
    # R3473: the door answered HTTP/1.0 to a 1.1 request, no 200 named a
    # Connection field, a 1.1 peer's second request met a reset, a 1.0
    # peer's keep-alive was ignored, Expect was unreachable and a
    # pipelined second request was lost - AC-FDPV14.
    # R3474: a 304 for a 55KB page declared Content-Length: 0, the root and
    # /healthz sent an ETag they never read back, HEAD + Range answered 206
    # with a 10-byte count, and HEAD + Range + gzip answered the identity
    # count while GET under the same headers was gzip - AC-FDPV15. R3475 added
    # AC-FDPV16 (If-Range in both shapes RFC 9110 allows). R3476 added
    # AC-FDPV17 (one Range header may name several segments). R3477 added
    # AC-FDPV18 (an overlapping or adjacent list answers each byte once).
    # AC-FDPV20 (a repeated conditional line is never half-executed).
    # AC-FDPV21 (two Accept-Encoding lines are one coding list).
    # AC-FDPV22 (two Transfer-Encoding or Connection lines are one list).
    # AC-FDPV23 (the whole Expect field is one list and meets no expectation).
    # AC-FDPV24 (Accept names the media types the reader will take).
    ("frontdoor-preview-pages",
     os.path.join("test_frontdoor_preview_pages.py"), 24),
    # R3482: tools/listing_price_history_board.py renders the SHIPPED
    # api_price_history envelopes (one shelf's base price, every append-only
    # revision, the current price and the revision count) as one openable
    # page - the shelf-level trail the seller cadence page does not show,
    # with who moved the price, by how much and in which direction. Six arms
    # AC-LPHB1..6: the replay law, the order law, the direction law, the quiet
    # shelf shape, the ASCII/registry dialect and the landed pair's own check.
    ("os-listing-price-history-board",
     os.path.join("..", "os", "test_listing_price_history_board.py"), 6),
    # R3483: tools/listing_metadata_history_board.py renders the SHIPPED
    # api_metadata_history envelopes (one shelf's base title/description,
    # every append-only revision, the current effective pair and the revision
    # count) as one openable page - the copy-repair trail the price history
    # page does not show, with which field moved, to what text and when. Six
    # arms AC-LMHB1..6: the replay law, the order law, the change law, the
    # unedited shelf shape, the ASCII/registry dialect and the landed pair's
    # own agreement with its json.
    ("os-listing-metadata-history-board",
     os.path.join("..", "os", "test_listing_metadata_history_board.py"), 6),
    # R3115: the 24h export-face age gate (os/export_freshness.py, AC-EXP1..6)
    # had zero production consumers - it ran only inside its own suite - while
    # the CEO card printed export_ts as a bare string. AC-FDC2 (six arms, ONE
    # criterion) was pinned in src/os/backlog.md BEFORE the card consumed it.
    ("frontdoor-face-age",
     os.path.join("test_frontdoor_face_age.py"), 1),
    # R3128: the tree-gate corpus reading (files / readable / bytes the flags
    # face already pays to read) was derived in one place and printed on one
    # closeout stdout line; of 2307 shipped faces exactly one ever carried the
    # key and the live one carries none. AC-FDC3 (four arms, ONE criterion) was
    # pinned in src/os/backlog.md BEFORE the card consumed it. AC-FDC4 (five
    # arms) was pinned at R3132 BEFORE the card stopped printing a malformed
    # block as a reading. R3133 added AC-FDC5: a block claiming more readings
    # than files is named as a defect too, because printing it would show
    # unread=-2 - while a legal shortfall still prints its unread reading.
    # R3134 added AC-FDC6: the third number is derived from the two counts on
    # the line, never copied from the face; a stored key that disagrees with
    # files-readable is a named defect and prints no numbers.
    # R3135 added a fifth (AC-FDC7): the fourth number `mb` is derived from
    # bytes too. Measured over 10 published blocks taken from 2316 face
    # revisions: every block states mb equal to round(bytes/1e6,1) and none is
    # missing it, while the only shipped corpus writer derives it from an
    # integer total and never reads an input mb - so a disagreeing or
    # unparseable key is a shape defect with no numbers, and a block that
    # states no bytes cannot be cross-checked at all. R3136 added a sixth
    # (AC-FDC8): the first two numbers are printed as the integers the line
    # computes with (a face stating readable=4.9 printed 4.9 while the gap used
    # 4), and a `files` that cannot be an integer is named as `files missing`
    # instead of rendered as `files=x` - the denominator cannot be re-derived
    # on a pure consumption face.
    ("frontdoor-corpus-card",
     os.path.join("test_frontdoor_corpus_card.py"), 6),
    # R3143: R3142 shipped the artifact-list age card with the block and NO
    # suite at all - measured while the same card gained its fold count. The
    # card renders rows/measurable/unmeasurable/oldest_days/over7/dup_rows/
    # distinct from the face's own block, prints the fold count only when the
    # face carries it (an older face stays byte-equal) and prints an absent
    # block as a named absence rather than a zero. AC-FDC9 (four arms, ONE
    # criterion) was pinned in src/os/backlog.md BEFORE this file existed.
    ("frontdoor-outs-age-card",
     os.path.join("test_frontdoor_outs_age_card.py"), 4),
    # R3223: R3222 published `chain {rows, broken, path}` into the export face,
    # and the only face still rendered after the loop stops named it nowhere -
    # zero placeholder, zero call site - so a broken replacement chain and a
    # chain that never existed looked alike on the card. AC-FDC13..14 (two
    # criteria) were pinned in src/os/backlog.md BEFORE this card existed.
    # R3224: the block carried no existence either, so a world with no ledger
    # and a world measured empty both read rows=0. AC-FDC15..16 (two more) were
    # pinned before the third state existed (2 -> 4).
    ("frontdoor-chain-card",
     os.path.join("test_frontdoor_chain_card.py"), 4),
    # R3230: R3229 published all seven census readings on the export face and
    # the CEO page carried ZERO consumer site for the block (probe
    # qa/probe-R3230.log: claims_consumer_sites=0), so the seven numbers were
    # readable only off a terminal that stops with the loop. AC-FDC17..19
    # (three criteria) were pinned in the R3230 PIN row BEFORE the card
    # existed; AC-FDC20 was added after landing the card proved that a data
    # value quoting a placeholder literal got substituted a second time.
    ("frontdoor-claims-card",
     os.path.join("test_frontdoor_claims_card.py"), 5),
    # R3233: the same claims block was derived twice - once for the static page
    # (tools/deliverable_index.py:claims_band) and once for the live card
    # (frontdoor.py:claims_card). Probed (qa/probe-R3233.log): zero shipped file
    # named both faces, they already disagreed on a block whose `present` was a
    # string, and a hand-drifted number in the landed page stayed silent under
    # --check while a drifted census_ts was caught. AC-CVP1..3 (three criteria)
    # were pinned in the R3233 PIN row BEFORE the shared judgement existed.
    ("claims-view-parity",
     os.path.join("test_claims_view_parity.py"), 3),
    # R3225: the three written faces carried 307 `rows=<n>` tokens and nothing
    # read one back; five of seven round-tagged `LEDGER ... rows=N` claims
    # disagreed with the ledger as that round's own commit recorded it
    # (qa/probe-R3225.log). AC-CLAIM1..3 (three criteria) were pinned in
    # src/os/backlog.md BEFORE the reader existed.
    # R3226: the counts were real but unnamed - every contradicted claim now
    # carries face/line/claimed number/source number/why. AC-CLAIM4..6 pinned
    # in the R3226 PIN row before the detail face existed.
    # R3227: the same nine were true when written, so the row publishes the
    # sub-count `historic=` beside `contradicted=` (never shrinking it);
    # AC-CLAIM7..9 pinned in the R3227 PIN row before the token existed.
    # R3359: AC-CLAIM10 pinned in the R3359 PIN row before the regex moved -
    # `rows=` now has to start a word, so compound identifiers
    # (`newest_rows=`, `window_rows=`) stop being counted as ledger claims.
    ("claim-census",
     os.path.join("test_claim_census.py"), 10),
    # R3119: the stage doors made "a refusal lands nothing" structural, but the
    # stage names still exist while they are written and a killed process can
    # leave one behind. Measured before the sweep existed: 0 shipped .py files
    # enumerate docs/, 3 name logs/ (all filtered by an archive prefix+suffix),
    # and a docs/ residue is NOT ignored by git - so the residue dirties the
    # tree the next round reads. AC-SR1 (six arms, ONE criterion) was pinned in
    # src/os/backlog.md BEFORE the module existed. R3120 added AC-SR2 (six
    # arms): the sweep's reach is the whole tree by suffix, because a named
    # --export can put the same residue anywhere and the old two-name list left
    # 12 of 16 planted residues unseen. R3122 added AC-SR4 (four arms): the
    # closeout's two walks became one, which the probe priced at 910.9ms each.
    ("os-stage-residue",
     os.path.join("..", "os", "test_stage_residue.py"), 4),
    # R3129: the corpus block's supply chain, measured before it was written.
    # R3128 published the tree-gate corpus reading but named "the other two
    # writers never supply it" as an open worry. The R3129 probe answered it by
    # file: of 2310 historical faces (1719 parsable) exactly two carry a corpus
    # block, the only absent->present transition is R3128's own landing commit,
    # and present->absent flips are ZERO. So the risk was on paper, not live -
    # and the way to keep it that way is an assertion, not a new refusal.
    # AC-CSC1 (five arms): every shipped non-test export_round.write call passes
    # corpus= and at least one exists; None publishes nothing while a measured
    # zero publishes a block; a non-measuring writer removes BOTH copies; the
    # grader's _set_line leaves both blocks verbatim; export_R2431 writes only
    # behind its __main__ guard and no importer calls its main. Pinned in
    # src/os/backlog.md at R3129 BEFORE the suite existed. R3130 added a second
    # criterion (AC-CSC2): a zero-file corpus is unpublishable because the
    # census refuses an empty/missing target with rc=3 before stats exists.
    # R3131 added a third (AC-CSC3): a corpus that cannot state `readable` is
    # also unpublishable - the one supply path writes all three counts in one
    # block and all 8 historical blocks carry readable.
    # R3133 added a fourth (AC-CSC4): readable > files is unpublishable too.
    # The census derives both counts from one enumeration (one scandir, one
    # increment inside the names loop), a private world of 4 entries with 2
    # denied reads reads 4/2, and all 10 historical blocks carry equal pairs -
    # so an over-count is a caller error, and refusing it keeps `unread`
    # non-negative by construction.
    # R3134 added a fifth (AC-CSC5): the third number is rebuilt from the two
    # counts, so a forged/unparseable/consistent input key can never leak into
    # the published block. Measured: one shipped store of that key, and no
    # published block has ever carried it.
    # R3135 added a sixth (AC-CSC6): the fourth number is derived by the writer
    # from the integer total as well - a forged mb cannot reach the published
    # block, the divisor is decimal with one place (MiB would read 484.5 for the
    # same bytes), mb cannot travel without bytes, and AST pins that the shipped
    # writer reads no mb key at all while storing exactly one derived value.
    # R3136 added a seventh (AC-CSC7): the first count is normalised too - a
    # `files` that cannot be an integer publishes nothing, files=5.9 publishes
    # 5, and AST pins that the published key is built from the name the single
    # int() store produced rather than from the caller's raw value.
    ("os-corpus-supply-chain",
     os.path.join("..", "os", "test_corpus_supply_chain.py"), 7),
    # R3613: the read-only half of the append face. Until it existed, asking
    # "can this carrier still take a line?" meant faking an append or reading
    # the tool source, so neither a sweep nor the closeout chain could take
    # that reading without side effects. It measures the same diseases the
    # write face refuses (parse, log shape, EOL, item caliber, append anchor,
    # newest ledger row, gate margin) and writes nothing. Criteria
    # AC-LAC1..AC-LAC6 were pinned in src/os/backlog.md at R3613, before the
    # flag and this suite existed. Appended at the END for the same reason as
    # every row above: a mid-list insert shifts each later suite's shard.
    ("os-logs-append-check",
     os.path.join("..", "os", "test_logs_append_check.py"), 23),
    # R3616: the count station of the replacement ledger (tools/qa_log.py
    # --ledger-check) published a bare `broken=N`; the qualification station
    # (tools/qa_chain_diagnose.py, AC-QCH1..6) owns that judgement, and the
    # count station now asks it in process. Criteria AC-LADJ1..AC-LADJ3 were
    # pinned in src/os/backlog.md at R3616, before the tool changed and this
    # suite existed. Appended at the END for the same reason as every row
    # above: a mid-list insert shifts each later suite's shard.
    ("os-ledger-adjudication",
     os.path.join("..", "os", "test_ledger_adjudication.py"), 3),
    # R3614: the closeout carrier row now also asks the append face in
    # process, so a carrier whose tail anchor no longer ends the file or whose
    # log carries no tokens row refuses the closeout instead of being caught by
    # the next writer. Criteria AC-CGA1..AC-CGA6 were pinned in
    # src/os/backlog.md at R3614, before the tool changed and this suite
    # existed. Appended at the END for the same reason as every row above: a
    # mid-list insert shifts each later suite's shard.
    ("os-closeout-carrier-append",
     os.path.join("..", "os", "test_closeout_carrier_append.py"), 19),
    # R3615: the opening scan (tools/face_sweep.py --gates) publishes the state
    # carrier's writability through the append face's own check, so the cheapest
    # station of a round asks the question the writer will ask at the last one.
    # Criteria AC-FSC1..AC-FSC6 were pinned in src/os/backlog.md at R3615,
    # before the tool changed and this suite existed.
    # R3673: this declaration was wrong from birth (R3615 shipped the suite
    # reading 18/18 while the row said 6, the headline-criteria count rather
    # than the printed arms). It now equals the printed count.
    ("os-face-sweep-carrier",
     os.path.join("..", "os", "test_face_sweep_carrier.py"), 18),
    # R3628: that CARRIER row dropped the round_main/round keys the append face
    # already returns, so a carrier that could take the next line but whose
    # newest round main was illegal read append_ok=true for a whole round and
    # was refused at the closeout gate instead. The row and the GATES summary
    # now forward both keys; a refused carrier invents none.
    # Criteria AC-FSR1..AC-FSR5 were pinned in src/os/backlog.md at R3628,
    # before the tool changed and this suite existed.
    ("os-face-sweep-carrier-round",
     os.path.join("..", "os", "test_face_sweep_carrier_round.py"), 15),
    # R3619: the CEO face's chain block (docs/status-export.json) published the
    # ledger's break COUNT and nothing else, so `broken=5` read as five lost
    # records on the one face a reader is asked to believe; the block now also
    # carries the qualification, read in that same place through the shipped
    # helper (qa_log.chain_reading, which asks qa_chain_diagnose in process).
    # Criteria AC-EXA1..AC-EXA5 were pinned in src/os/backlog.md at R3619,
    # before the tool changed and this suite existed.
    ("os-export-chain-adjudication",
     os.path.join("..", "os", "test_export_chain_adjudication.py"), 5),
    # R3620: the chain page republishes the export's own eight-key chain block
    # (present/rows/broken/path + partial/declared/unexplained/adjudication)
    # through status_export_fresh.chain_face, so the page a reader opens states
    # the judgement beside the count. Criteria AC-FYCQ1..AC-FYCQ5 were pinned in
    # src/os/backlog.md at R3620, before the tool changed and this suite existed.
    ("os-first-yuan-record-chain",
     os.path.join("..", "os", "test_first_yuan_chain_record_chain.py"), 5),
    # R3621: the CEO face's chain block published broken=5 beside
    # partial+declared=6 and named neither the difference nor the row behind
    # it; the block now carries `excused`, filled from the SAME ledger_report
    # the count station already read, so broken + excused reconciles with the
    # adjudicated breaks on the export and on the chain page. Criteria
    # AC-EXE1..AC-EXE5 were pinned in src/os/backlog.md at R3621, before the
    # tools changed and this suite existed.
    ("os-export-chain-excused",
     os.path.join("..", "os", "test_export_chain_excused.py"), 5),
    # R3626: the append writer now asks the same round-main reader the closeout
    # gate asks, so an undated or unlabelled main row is refused BEFORE the
    # write instead of by the gate after it (the R3623 window paid a second
    # tick and left R3624 empty). Criteria AC-LAR1..AC-LAR6 were pinned in
    # src/os/backlog.md at R3626, before the tool changed and this suite
    # existed.
    ("os-logs-append-round-main",
     os.path.join("..", "os", "test_logs_append_round_main.py"), 18),
    # R3627: the companion law - a ledger row may not land before the round it
    # names exists (E_LAP_ROUND_ORPHAN), and the read face publishes the same
    # verdict as a reading. Criteria AC-LRO1..AC-LRO6 were pinned in
    # src/os/backlog.md at R3627, before the tool changed and this suite
    # existed.
    ("os-logs-append-round-orphan",
     os.path.join("..", "os", "test_logs_append_round_orphan.py"), 17),
    # R3629: check_round_main_shape() judges one round (the newest) by design,
    # so the main line of every FOLDED round was never asked about by any face
    # - measured this window: 2109 archived rounds, 68 with no dated line and
    # 847 dated but unlabelled. audit_archive() now derives rounds_total /
    # rounds_without_main / rounds_without_label through the SAME two regexes
    # the round-main law uses, audit_scope() republishes them and the
    # archive_payload line carries the counts. PUBLISHED only: the archives are
    # frozen history whose pre-law rounds legitimately carry no label, so the
    # VERDICT and the exit code do not move. Criteria AC-ARM1..AC-ARM3 were
    # pinned in src/os/backlog.md at R3629, before the module changed and this
    # suite existed.
    ("os-ledger-archive-round-main",
     os.path.join("..", "os", "test_ledger_archive_round_main.py"), 19),
    # R3641: the union face published archived_missing as a count and never
    # the rounds behind it, so a reader of the default face could not tell
    # WHICH frozen rounds it named. AC-AMID1..AC-AMID5 were pinned in
    # src/os/backlog.md at R3641 before the module changed and this suite
    # existed; the ids now ride the scope line as a capped tail and nothing
    # about the VERDICT moves.
    ("os-ledger-scope-ids",
     os.path.join("..", "os", "test_ledger_scope_ids.py"), 23),
    # R3633: the evidence face spoke two receipt kinds while the exemption
    # table already carried four, so two rounds the law excused by name were
    # published as "no receipt". AC-FCEX1..AC-FCEX4 were pinned in
    # src/os/backlog.md at R3633, before the law module, the tool or this
    # suite changed; the class axis keeps its receipt fact and the law axis
    # is published beside it.
    ("os-fold-carry-evidence-law",
     os.path.join("..", "os", "test_fold_carry_evidence_law.py"), 4),
    # R3634: one evidence run walked every archive twice (measured: six opens
    # over three files), because evidence() read the tree once through
    # census() and once for itself. AC-FCW1..AC-FCW4 were pinned in
    # src/os/backlog.md at R3634, before the tool or this suite changed; the
    # arm counts real opens through a wrapper, so a second walk cannot hide.
    # R3635: the walk became a full read (numbered lines plus windows), so the
    # receipt scan, the budget-bound scan and census's exemption reading stop
    # opening the archives again - one evidence run went 12 opens to 3 and one
    # census run 6 to 3 (measured before and after). AC-FCW1 was re-pointed and
    # AC-FCW2 strengthened at R3635; AC-FCW5/AC-FCW6 pin the view's equality
    # to a path read and its authority when truncated.
     ("os-fold-carry-single-walk",
      os.path.join("..", "os", "test_fold_carry_census_single_walk.py"), 6),
    # R3638: the face is written BEFORE the commit that ships it, so the half
    # that won the stamp is dirty and renders 'mtime'; that commit makes the
    # same content clean and the same pair re-derives as 'commit' for the same
    # date. Whole-line equality asked the face to predict its own commit, so
    # every product round opened with AC-EXPW1 red for one window (measured:
    # VERDICT FAIL 1, same pair, same date, only the clock token differing).
    # The clock may now LAG one step on an unchanged date and may never LEAD.
    # Criteria AC-EXPCLK1..AC-EXPCLK4 were pinned in src/os/backlog.md at
    # R3638, before the tool changed and this suite existed.
    ("os-export-pair-clock",
     os.path.join("..", "os", "test_export_pair_clock.py"), 15),
    ]

FAILS = 0


class Tee(object):
    """Stream to the console and mirror everything to a utf-8 log file."""

    def __init__(self, path):
        self.file = open(path, "w", encoding="utf-8", newline="\n")
        self.stdout = sys.stdout

    def write(self, data):
        self.file.write(data)
        try:
            self.stdout.write(data)
        except UnicodeEncodeError:
            # console is locale-encoded (cp936 here); never let an
            # echo kill the run - lossy for console only, file stays
            # full-fidelity utf-8
            enc = getattr(self.stdout, "encoding", None) or "ascii"
            self.stdout.write(
                data.encode(enc, "replace").decode(enc, "replace"))

    def flush(self):
        self.file.flush()
        self.stdout.flush()

    def close(self):
        self.file.close()


def note(ok, line):
    global FAILS
    if not ok:
        FAILS += 1
    print("%s %s" % ("PASS" if ok else "FAIL", line), flush=True)


def suite_timeout(label):
    """R2479 AC-RSC2: one declared override per suite label, else the cap."""
    return SUITE_TIMEOUT_OVERRIDES.get(label, SUITE_TIMEOUT_S)


def run_cmd(cmd, cwd, timeout=None):
    # single-dialect child pipes: every child is forced to EMIT utf-8
    # (PYTHONIOENCODING injected over a copy of the ambient env, so
    # whatever the calling shell set is overridden) and the runner
    # DECODES the pipe as utf-8 explicitly - the machine locale never
    # participates. Locale-dependent decode is how mixed-dialect
    # evidence bytes were born (R1791/R1792 raw cp936 in the files,
    # R1824/R1825 child-utf-8-bytes-decoded-as-cp936 mojibake).
    # R2479: the cap is the named constant unless a caller declares one.
    cap = SUITE_TIMEOUT_S if timeout is None else timeout
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True,
                               encoding="utf-8", errors="replace", cwd=cwd,
                               timeout=cap, env=env)
        return proc.returncode, proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        # A loaded machine must not abort the whole battery: R2393 leg 3
        # and R2466 leg 2 both died at exactly the cap on a suite whose
        # own measured leg was 268s, which is load and not a code defect.
        # The timeout is recorded as one FAILED suite carrying every line
        # the child produced, so the run still reaches its summary and the
        # red leg stays readable. R2479: the marker names the cap that
        # actually ran, so an operator never has to read the source.
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        out = (out or "").rstrip("\n")
        marker = "TIMEOUT suite exceeded the %ds per-suite cap" % cap
        return 124, (out + "\n" + marker) if out else marker


def echo(out):
    for line in out.splitlines():
        print("  | %s" % line)


def phase_freeze_law():
    """R2840 AC-HK8: ask the freeze-round law before the first suite runs.

    The law is the one at src/os/one_off_round_scripts.py; this leg adds no
    traversal and no shape regex of its own, so the battery cannot disagree
    with closeout or with the commit hook about what a one-off is.
    """
    law_dir = os.path.join(os.path.dirname(BASE), "os")
    if law_dir not in sys.path:
        sys.path.insert(0, law_dir)
    import one_off_round_scripts as _oor

    root = os.path.dirname(os.path.dirname(BASE))
    report, code = _oor.audit(root)
    if code == 2:
        print("FREEZE LAW REFUSE refused=%d freeze=%d files=%s"
              % (len(report["refused"]), report["freeze"],
                 ",".join(report["refused"])), flush=True)
        return False
    if code != 0:
        print("FREEZE LAW ERROR code=%d scope=%s"
              % (code, report.get("scope")), flush=True)
        return False
    print("FREEZE LAW OK scanned=%d one_offs=%d max_round=%d freeze=%d"
          % (report["scanned"], report["one_offs"], report["max_round"],
             report["freeze"]), flush=True)
    return True


# R3314 AC-RCA6: the third cell of every SUITES row is a THIRD fact written by
# hand, and until now nothing graded it against the suite's own declaration.
# Measured on the live registry at R3314 before any code moved: 760 rows /
# 6331 criteria, 245 suites carry `EXPECTED_CRITERIA = N`, 463 carry none and
# print no criteria number at all (163 distinct epilogue shapes), and every one
# of the 245 agrees with the table - which is why the drift had never been
# visible. The seam is a single anchored assignment, so a suite's own constant
# is read without executing it and without a second trailing-shape regex.
EXPECTED_CRIT_RE = re.compile(r"(?m)^EXPECTED_CRITERIA[ \t]*=[ \t]*(\d+)"
                              r"[ \t]*(?:#.*)?$")


def registry_dups(rows):
    """R3324: the duplicate-label face ALONE, so a consumer that needs only
    this law does not pay for the file reads the declaration face costs. It is
    the SAME law registry_declarations asks - one implementation, two callers -
    which is why the matrix writer can refuse with the runner's own word
    instead of growing a second opinion."""
    counts = {}
    for label, _rel, _crit in rows:
        counts[label] = counts.get(label, 0) + 1
    return sorted(label for label, n in counts.items() if n > 1)


def registry_declarations(rows):
    """R3314 AC-RCA6: ask each suite what count it declares, then answer the
    whole registry face as (declared, inherited, drift, dups, zeros).

    drift is [(label, table_cell, suite_declaration)]; dups and zeros are
    label lists. A suite with no declaration is legal and counted as
    inherited, so the 463 legacy rows keep running exactly as before."""
    dups = registry_dups(rows)
    zeros = [label for label, _rel, crit in rows if int(crit) <= 0]
    declared = 0
    drift = []
    for label, rel, crit in rows:
        path = os.path.join(BASE, rel)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except (IOError, OSError):
            # a missing suite is the run's own finding, not a registry one
            continue
        match = EXPECTED_CRIT_RE.search(text)
        if match is None:
            continue
        declared += 1
        if int(match.group(1)) != int(crit):
            drift.append((label, int(crit), int(match.group(1))))
    return declared, len(rows) - declared, drift, dups, zeros


def registry_absent(rows):
    """R3315 AC-RCA7: name the rows whose suite path is not on disk.

    The declaration reader treats an unreadable file as `continue`, so a
    renamed or absent suite was counted as `inherited` - indistinguishable
    from a suite that simply declares no count. A full run would catch it
    through the suite's own exit code, but a `--only` run of other rows never
    touches it while the REGISTRY line still claims it inherited a cell.
    Returns [(label, rel)]."""
    missing = []
    for label, rel, _crit in rows:
        if not os.path.exists(os.path.join(BASE, rel)):
            missing.append((label, rel))
    return missing


def phase_registry(rows):
    """R3314 AC-RCA6 / R3315 AC-RCA7: refuse a registry whose hand-written
    count disagrees with the suite that owns the number, and refuse a row
    whose suite file is absent, BEFORE the first suite starts.

    One line is always published so a green gate is a readable fact rather than
    a silence; every refusal names its own shape. `inherited` counts only rows
    that really have no declaration, and the three buckets sum to the row
    count."""
    declared, inherited, drift, dups, zeros = registry_declarations(rows)
    missing = registry_absent(rows)
    inherited -= len(missing)
    print("REGISTRY rows=%d declared=%d inherited=%d missing=%d dup=%d"
          " zero=%d drift=%d"
          % (len(rows), declared, inherited, len(missing), len(dups),
             len(zeros), len(drift)), flush=True)
    for label, rel in missing:
        print("E_RCA_MISSING_PATH label=%s path=%s" % (label, rel),
              flush=True)
    for label, table, suite in drift:
        print("E_RCA_CRIT_DRIFT label=%s table=%d suite=%d"
              % (label, table, suite), flush=True)
    for label in dups:
        print("E_RCA_DUP_LABEL label=%s" % label, flush=True)
    for label in zeros:
        print("E_RCA_ZERO_CRIT label=%s" % label, flush=True)
    return not drift and not dups and not zeros and not missing


# R3316 AC-RCA9: 515 of the 761 rows declare no count at the source layer, so
# their table cell is a hand-written fact nothing graded. Measured at R3316
# over all 761 sources (read-only, ast+e, no suite executed): 503 of those 515
# carry their own verdict fraction (`n/m`) in the output, 478 of them on a line
# that starts with SUITE, and exactly 1 carries neither shape. That fraction is
# the suite's own statement about how many criteria it ran, so a GREEN suite
# whose fraction reads n/n must agree with the table cell - a disagreement
# means one of the two facts is stale and the leg stops by name. The gate stays
# silent where it cannot know: an exit!=0 suite is already red, a fraction
# whose numerator differs from its denominator is self-inconsistent (the
# launcher family prints "SUITE FAIL <failed>/<total>"), and a suite that
# prints no fraction is counted as ungraded instead of assumed green. What it
# cannot see is a table cell and a suite that both went stale together; that
# remainder is named in the R3316 round entry, not closed here.
RUNTIME_VERDICT_RE = re.compile(r"(?m)^[ \t]*SUITE\b[^\n]*?(\d+)\s*/\s*(\d+)")
RUNTIME_CRIT_DRIFT = []


def parse_runtime_verdict(out):
    """R3316 AC-RCA9: read the first SUITE-anchored `n/m` out of a suite's own
    output and answer (numerator, denominator), or None when it printed none."""
    match = RUNTIME_VERDICT_RE.search(out or "")
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def runtime_crit_drift(observations):
    """R3316 AC-RCA9: grade each (label, crit, code, out) against the count the
    suite itself published. Answers (graded, ungraded, drift) where drift is
    [(label, table, suite)]; only a self-consistent GREEN fraction is graded,
    for the three silences named above the constant."""
    graded = 0
    ungraded = 0
    drift = []
    for label, crit, code, out in observations:
        verdict = parse_runtime_verdict(out)
        if verdict is None or code != 0 or verdict[0] != verdict[1]:
            ungraded += 1
            continue
        graded += 1
        if verdict[1] != int(crit):
            drift.append((label, int(crit), verdict[1]))
    return graded, ungraded, drift


# R3318 AC-RCA11: the return shape is named where it is born. A namedtuple is
# still a tuple, so every positional reader keeps working unchanged, while
# _fields states the order once. R3313 changed bool -> triple and two readers
# went stale because the shape existed only in the caller's unpack line; a
# swapped order would have been silent even at length three.
PhaseSuites = collections.namedtuple("PhaseSuites", "green rows criteria")


def phase_suites(selected=None):
    """R3313 AC-RCA2/AC-RCA4: every selected suite announces itself BEFORE
    it runs, so a leg that needs minutes is observable while it moves
    instead of silent until it returns. R3316 AC-RCA9/AC-RCA10 adds the
    runtime count reading: a green suite whose own fraction disagrees with
    the table cell stops the leg by name. R3318 AC-RCA11 names the return:
    PhaseSuites(green, rows, criteria), a tuple whose _fields is the order
    contract."""
    # R3317 contract note: the triple IS the contract. Consumers must unpack
    # all three; a bare truthiness test is the stale shape that read red in
    # two suites after R3313 changed the return type.
    rows = SUITES if selected is None else [
        row for row in SUITES if row[0] in selected]
    green = 0
    total = 0
    observed = []
    for idx, (label, rel, crit) in enumerate(rows, 1):
        path = os.path.join(BASE, rel)
        t0 = time.time()
        print("SUITE %d/%d %s starting (criteria=%d)"
              % (idx, len(rows), label, crit), flush=True)
        code, out = run_cmd([sys.executable, path],
                            cwd=os.path.dirname(path),
                            timeout=suite_timeout(label))
        echo(out)
        passes = len(re.findall(r"(?m)^PASS\b", out))
        fails = len(re.findall(r"(?m)^FAIL\b", out))
        total += crit
        ok = code == 0
        if ok:
            green += 1
        observed.append((label, crit, code, out))
        note(ok, "suite %s exit=%d pass-lines=%d fail-lines=%d criteria=%d %.1fs"
             % (label, code, passes, fails, crit, time.time() - t0))
    graded, ungraded, drift = runtime_crit_drift(observed)
    del RUNTIME_CRIT_DRIFT[:]
    RUNTIME_CRIT_DRIFT.extend(drift)
    print("RUNTIME-CRIT graded=%d ungraded=%d drift=%d"
          % (graded, ungraded, len(drift)), flush=True)
    for label, table, suite in drift:
        print("E_RCA_RUN_CRIT_DRIFT label=%s table=%d suite=%d"
              % (label, table, suite), flush=True)
    if drift:
        note(False, "runtime-crit drift=%d graded=%d ungraded=%d"
             % (len(drift), graded, ungraded))
    note(green == len(rows),
         "suites %d/%d green, expected criteria total=%d, suite cap=%ds"
         " overrides=%d"
         % (green, len(rows), total, SUITE_TIMEOUT_S,
            len(SUITE_TIMEOUT_OVERRIDES)))
    return PhaseSuites(green, len(rows), total)


def _parse_only(args):
    """R3313 AC-RCA1: --only may stand anywhere and every other argument
    keeps its positional meaning (the first one is the evidence path).
    Returns (rest, only) where only is None when the flag was absent and
    the empty string when it carried no value."""
    rest = []
    only = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--only":
            i += 1
            only = args[i] if i < len(args) else ""
        elif arg.startswith("--only="):
            only = arg[len("--only="):]
        else:
            rest.append(arg)
        i += 1
    return rest, only


def _parse_registry_only(args):
    """R3315 AC-RCA8: --registry-only grades the WHOLE table and starts no
    suite, so a reader who runs one row can still ask whether the registry as
    a whole is clean. Every other argument keeps its positional meaning."""
    rest = []
    flag = False
    for arg in args:
        if arg == "--registry-only":
            flag = True
        else:
            rest.append(arg)
    return rest, flag


def _select_suites(spec):
    """R3313 AC-RCA3: resolve the --only spec against the SUITES labels.
    Refusal happens BEFORE any suite starts, so a bad selector costs no
    suite time and can never be mistaken for a partial green run."""
    import difflib
    labels = [row[0] for row in SUITES]
    picked = []
    for part in spec.split(","):
        name = part.strip()
        if not name:
            print("E_RCA_BAD_ONLY empty selector in --only=%r" % spec,
                  flush=True)
            return None
        if name not in labels:
            near = difflib.get_close_matches(name, labels, 3)
            print("E_RCA_BAD_ONLY unknown=%s known=%d near=%s"
                  % (name, len(labels), ",".join(near) or "-"), flush=True)
            return None
        if name not in picked:
            picked.append(name)
    return picked


TMP_TOOL = os.path.join(BASE, os.pardir, "os", "sweep_suite_tmp.py")


def sweep_run_worlds(started_at):
    """AC-TMP1..AC-TMP6: reclaim only the sandbox worlds this very run
    created, through the one ownership/probe implementation that lives
    in src/os/sweep_suite_tmp.py (reuse, never a second copy).

    Fail-open by contract: a missing or broken tool leaves the battery
    verdict untouched. Returns a report dict or None.
    """
    import importlib.util
    try:
        spec = importlib.util.spec_from_file_location(
            "sweep_suite_tmp", TMP_TOOL)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.sweep_run_temps(
            tempfile.gettempdir(), started_at, execute=True)
    except Exception as exc:  # noqa: BLE001 - fail-open is the contract
        print("TMP RECLAIM skipped: %s" % exc.__class__.__name__, flush=True)
        return None


def build_demo_state(db_path):
    """Canonical ledger demo state via the public API only (reuse law)."""
    sys.path.insert(0, LEDGER)
    import ledger as L  # noqa: E402 (product module, reuse-not-copy)
    with open(os.path.join(LEDGER, "config.json"), encoding="utf-8") as handle:
        cfg = json.load(handle)
    led = L.Ledger(db_path, cfg)
    led.mint_to_pool("pool:reward", 500, "DEMO-MINT-1")
    led.mint_to_pool("pool:share", 300, "DEMO-MINT-2")
    led.ensure_account("usr:demo1", "AV-DEMO-1")
    led.ensure_account("usr:demo2", "AV-DEMO-2")
    led.grant_reward("usr:demo1", "login", "DEMO-EVT-1")
    led.record_gate_pass("DEMO-EVT-G1")
    led.grant_reward("usr:demo1", "cocreate", "DEMO-EVT-G1")
    led.share_from_pool("pool:share", "usr:demo2", 40, "DEMO-SHARE-1")
    led.spend("usr:demo2", 10, "DEMO-ORDER-1")
    led.close()


def phase_reconcile(tmp):
    db = os.path.join(tmp, "ledger.db")
    build_demo_state(db)
    code, out = run_cmd([sys.executable, os.path.join(LEDGER, "reconcile.py"),
                         db], cwd=LEDGER)
    echo(out)
    note(code == 0 and "RECONCILE PASS" in out,
         "reconcile ledger-demo exit=%d (expect 0, clean eight checks)" % code)
    tampered = os.path.join(tmp, "ledger-tampered.db")
    shutil.copyfile(db, tampered)
    conn = sqlite3.connect(tampered)
    conn.execute("UPDATE ledger_accounts SET balance = balance + 1"
                 " WHERE account_id = 'usr:demo1'")
    conn.commit()
    conn.close()
    code2, out2 = run_cmd([sys.executable, os.path.join(LEDGER, "reconcile.py"),
                           tampered], cwd=LEDGER)
    echo(out2)
    note(code2 == 2 and "RECONCILE FAIL" in out2,
         "reconcile tamper-control exit=%d (expect 2, FAIL detected)" % code2)


def _pay_grant_chain(pay, chans, product_id, avatar, nonce):
    """create -> place -> valid mock callback -> granted (public API
    only); returns the granted order_id (AC-RA6 happy leg)."""
    resp = pay.create_order(product_id, avatar)
    oid = resp["order_id"]
    pay.place_order(oid)
    amount = pay.order_detail(oid)["amount_cent"]
    cb = chans[resp["channel"]].make_callback(oid, amount, nonce)
    pay.handle_callback(cb)
    return oid


def build_pay_demo_state(tmp):
    """Canonical pay demo state via the pay/ledger/lobby public APIs
    only (AC-RA6): two granted orders (the share_observation order
    drives a real conversion-bridge share entry, pack_compute_19_9 a
    plain grant) plus one order left in 'created'."""
    _wire_paths()
    import orders as O                                  # pay product
    import adapters as A                                # pay product
    import store as lobby_store                         # lobby product
    from ledger import Ledger                           # ledger product
    cfg = _load_json(os.path.join(PAY, "config.json"))
    led_cfg = _load_json(os.path.join(LEDGER, "config.json"))
    events = lobby_store.EventStore(os.path.join(tmp, "pay-events.db"))
    led = Ledger(os.path.join(tmp, "pay-ledger.db"), led_cfg)
    led.mint_to_pool("pool:share", 1000000, "SETTLE-PAY-1", "settlement")
    pay = O.PayOrders(cfg, os.path.join(tmp, "pay.db"), events, led)
    chans = A.from_config(cfg)
    oid_share = _pay_grant_chain(pay, chans, "share_observation",
                                 "AV-PAY-DEMO-1", "n-pay-demo-1")
    oid_pack = _pay_grant_chain(pay, chans, "pack_compute_19_9",
                                "AV-PAY-DEMO-2", "n-pay-demo-2")
    pay.create_order("pack_compute_19_9", "AV-PAY-DEMO-3")  # stays created
    pay.close()
    led.close()
    # R1746 notify leg (public API only): one grant-then-revoke pair -
    # shipped config stays byte-identical (default template registry
    # approved=0 = honest pending state: grants/revoke faces exercise,
    # the send face stays zero-row); the same-second grant lands dead
    # per R1740 ruling 2, so the demo pair is a dead account the
    # revoke checks verify against.
    import notify as N                                  # pay product
    nface = N.PayNotifyFace(cfg, os.path.join(tmp, "pay_notify.db"),
                            pay_db=os.path.join(tmp, "pay.db"))
    nface.grant_authorization("AV-PAY-DEMO-1",
                              "tpl_pay_success_pending_ceo", "once")
    nface.revoke_authorization("AV-PAY-DEMO-1",
                               "tpl_pay_success_pending_ceo")
    nface.close()
    return {"pay_db": os.path.join(tmp, "pay.db"),
            "ledger_db": os.path.join(tmp, "pay-ledger.db"),
            "notify_db": os.path.join(tmp, "pay_notify.db"),
            "config": os.path.join(PAY, "config.json"),
            "tamper_order": oid_pack}


def phase_pay_reconcile(tmp):
    world = build_pay_demo_state(tmp)
    code, out = run_cmd([sys.executable, os.path.join(PAY, "reconcile.py"),
                         world["pay_db"], world["config"], world["ledger_db"],
                         world["notify_db"]], cwd=PAY)
    echo(out)
    note(code == 0 and "reconcile: PASS checks=8/8" in out,
         "reconcile pay-demo exit=%d (expect 0, clean eight checks)" % code)
    tampered = os.path.join(tmp, "pay-tampered.db")
    shutil.copyfile(world["pay_db"], tampered)
    conn = sqlite3.connect(tampered)
    # tamper posture per the suite's AC-Y12 amount family: the amount
    # lock trigger is dropped first (injection posture), then the
    # granted order's locked price is bumped
    conn.execute("DROP TRIGGER trg_order_amount_lock")
    conn.execute("UPDATE pay_orders SET amount_cent = amount_cent + 1"
                 " WHERE order_id = ?", (world["tamper_order"],))
    conn.commit()
    conn.close()
    code2, out2 = run_cmd([sys.executable, os.path.join(PAY, "reconcile.py"),
                           tampered, world["config"], world["ledger_db"],
                           world["notify_db"]], cwd=PAY)
    echo(out2)
    note(code2 == 2 and "reconcile: FAIL" in out2,
         "reconcile pay-tamper exit=%d (expect 2, FAIL detected)" % code2)
    # R1746 revokes tamper leg: clean pay db + tampered notify copy with
    # both postures injected - a dangling revoke (pair with zero grant
    # history) and a dead-account sent row (post-cutoff 'sent' on the
    # demo's dead pair) - both revoke checks must FAIL and be named.
    tampered_notify = os.path.join(tmp, "pay-notify-tampered.db")
    shutil.copyfile(world["notify_db"], tampered_notify)
    nconn = sqlite3.connect(tampered_notify)
    nconn.execute(
        "INSERT INTO pay_notify_revokes (revoke_id, census_avatar_id,"
        " template_id, ts_utc) VALUES ('rv-dangling-demo',"
        " 'AV-NO-GRANT-DEMO', 'tpl_pay_success_pending_ceo',"
        " '2026-10-10T00:00:00Z')")
    nconn.execute(
        "INSERT INTO pay_notify_log (send_id, census_avatar_id, order_id,"
        " template_id, reason, status, ts_utc) VALUES ('sn-dead-demo',"
        " 'AV-PAY-DEMO-1', 'ORD-DEMO', 'tpl_pay_success_pending_ceo',"
        " 'payment_success', 'sent', '2999-01-01T00:00:00Z')")
    nconn.commit()
    nconn.close()
    code3, out3 = run_cmd([sys.executable, os.path.join(PAY, "reconcile.py"),
                           world["pay_db"], world["config"],
                           world["ledger_db"], tampered_notify], cwd=PAY)
    echo(out3)
    note(code3 == 2 and "revoke_ref" in out3 and "revoke_dead" in out3
         and "[FAIL] revoke_ref" in out3 and "[FAIL] revoke_dead" in out3,
         "reconcile pay-tamper-revokes exit=%d (expect 2, revoke FAILs"
         " detected and named)" % code3)


def _tier_products(pcfg):
    """Sandbox dock face (same three rows as the member suite): pay
    price rows whose entitlement keys are the member catalog product
    keys - real tier prices stay a [needs-CEO] approval face."""
    for key, cents in (("tier_experience", 1990), ("tier_mayor", 4990),
                       ("tier_cocreator", 9900)):
        pcfg["products"][key] = {
            "channel": "virtual", "price_cent": cents, "share_tokens": 0,
            "entitlement": "tier:" + key.split("_", 1)[1],
            "copy": "sandbox dock product: %s tier" % key}
    return pcfg


def build_member_demo_state(tmp):
    """Canonical member demo state via the member/pay/ledger public
    APIs only (AC-RA8): mayor-tier activation on a real pay grant,
    consume 7 + refund 5 (journal discipline), voucher text-set and
    use (voucher lifecycle + audit faces)."""
    _wire_paths()
    import member as MB                                # member product
    import orders as O                                 # pay product
    import adapters as A                               # pay product
    import store as lobby_store                        # lobby product
    from ledger import Ledger                          # ledger product
    mcfg = _load_json(os.path.join(MEMBER, "config.json"))
    pcfg = _tier_products(_load_json(os.path.join(PAY, "config.json")))
    led_cfg = _load_json(os.path.join(LEDGER, "config.json"))
    events = lobby_store.EventStore(os.path.join(tmp, "member-events.db"))
    led = Ledger(os.path.join(tmp, "member-ledger.db"), led_cfg)
    led.mint_to_pool("pool:share", 1000000, "SETTLE-MEMBER-1", "settlement")
    pay = O.PayOrders(pcfg, os.path.join(tmp, "member-pay.db"), events, led)
    chans = A.from_config(pcfg)
    store = MB.MemberStore(mcfg, os.path.join(tmp, "member.db"), pay)
    oid = _pay_grant_chain(pay, chans, "tier_mayor", "AV-MEMBER-DEMO-1",
                           "n-member-demo-1")
    gid = pay.grants_for("AV-MEMBER-DEMO-1")["items"][-1]["grant_id"]
    activated = store.activate(gid, "AV-MEMBER-DEMO-1")
    store.consume_credits("AV-MEMBER-DEMO-1", 7, ref="svc-1",
                          ref_type="service_ticket")
    store.refund_credits("AV-MEMBER-DEMO-1", 5,
                         activated["period_id"], ref="svc-1")
    store.set_voucher_text("AV-MEMBER-DEMO-1", "building_naming",
                           "harbor gate")
    store.use_voucher("AV-MEMBER-DEMO-1", "building_naming")
    store.close()
    pay.close()
    led.close()
    return {"member_db": os.path.join(tmp, "member.db"),
            "pay_db": os.path.join(tmp, "member-pay.db"),
            "ledger_db": os.path.join(tmp, "member-ledger.db"),
            "config": os.path.join(MEMBER, "config.json")}


def phase_member_reconcile(tmp):
    world = build_member_demo_state(tmp)
    args = ["--member-db", world["member_db"], "--pay-db", world["pay_db"],
            "--ledger-db", world["ledger_db"], "--config", world["config"]]
    code, out = run_cmd([sys.executable, os.path.join(MEMBER, "reconcile.py")]
                        + args, cwd=MEMBER)
    echo(out)
    note(code == 0 and "PASS: 6 checks clean" in out,
         "reconcile member-demo exit=%d (expect 0, clean six checks)" % code)
    tampered = os.path.join(tmp, "member-tampered.db")
    shutil.copyfile(world["member_db"], tampered)
    conn = sqlite3.connect(tampered)
    victim = conn.execute("SELECT audit_id FROM member_audit WHERE"
                          " kind = 'credits' LIMIT 1").fetchone()
    conn.execute("DELETE FROM member_audit WHERE audit_id = ?",
                 (victim[0],))
    conn.commit()
    conn.close()
    code2, out2 = run_cmd([sys.executable, os.path.join(MEMBER, "reconcile.py")]
                          + ["--member-db", tampered, "--pay-db",
                             world["pay_db"], "--ledger-db",
                             world["ledger_db"], "--config",
                             world["config"]], cwd=MEMBER)
    echo(out2)
    note(code2 == 2 and "FAIL:" in out2,
         "reconcile member-tamper exit=%d (expect 2, FAIL detected)" % code2)


SHELL_CAPTURE_LABEL = ("no evidence path: shell-capture mode, "
                       "evidence dialect follows the caller")


def main(argv):
    # pin the runner's own console/redirect stream to utf-8 as well,
    # so a no-argv shell-captured run (the R1791/R1792/R1824/R1825
    # evidence writer mode) lands single-dialect too; the Tee mirror
    # holds this reconfigured stream. Cosmetic-only on a real console.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    rest, only = _parse_only(argv[1:])
    rest, registry_only = _parse_registry_only(rest)
    if len(rest) < 1:
        # R1836 AC-SL1 (pre-registered in state/queue/tech.md before
        # this code): with no evidence path the output goes to whoever
        # captures us - say so as the very first line so a captured
        # evidence file is mechanically identifiable as shell-capture
        # mode (writer-census / R1827 archaeology faces). Printed
        # before phase_suites, so the label is structurally first.
        print(SHELL_CAPTURE_LABEL, flush=True)
    tee = None
    if len(rest) > 0:
        tee = Tee(rest[0])
        sys.stdout = tee
    t0 = time.time()
    if registry_only and only is not None:
        # R3315 AC-RCA8(b): the whole-table question and the one-row question
        # are different questions, so the flags are refused together instead
        # of one silently winning.
        print("E_RCA_FLAG_CLASH --registry-only grades the whole table and "
              "cannot be combined with --only=%s" % only, flush=True)
        if tee is not None:
            sys.stdout = tee.stdout
            tee.close()
        return 2
    if registry_only:
        # R3315 AC-RCA8(a): grade the whole table and start no suite. The
        # sentence says what was NOT checked - this entry reads the registry
        # source only, so it says nothing about the tree law or any suite.
        reg_ok = phase_registry(SUITES)
        # R3318 board question three: no suite ran, so there is no runtime
        # count to publish. The line says why it is absent instead of quoting
        # numbers from an older log, which would read as a fresh measurement.
        print("RUNTIME-CRIT skipped=registry-only reason=no-suite-executed",
              flush=True)
        print("REGISTRY-ONLY rows=%d criteria=%d suites_started=0"
              " tree_law=not-run %s"
              % (len(SUITES), sum(int(row[2]) for row in SUITES),
                 "PASS" if reg_ok else "FAIL"), flush=True)
        if tee is not None:
            sys.stdout = tee.stdout
            tee.close()
        return 0 if reg_ok else 2
    selected = None
    if only is not None:
        # R3313 AC-RCA3: a bad selector stops here, before the law phase
        # and before any suite, so it can never be read as a partial green.
        selected = _select_suites(only)
        if selected is None:
            if tee is not None:
                sys.stdout = tee.stdout
                tee.close()
            return 2
    law_ok = phase_freeze_law()
    # R2842 AC-FLC2/AC-FLC5: a refused tree stops HERE. Asking the law before
    # the suites was not enough - it still burned the whole leg and only said
    # FAIL at the end, so a contaminated tree paid for hundreds of readings
    # nobody can use. The refusal is now the battery's first exit, and the
    # verdict branch below no longer re-judges a law that already returned.
    if not law_ok:
        print("RUNNER FAIL (freeze law refused a per-round one-off): "
              "aborted before the first suite", flush=True)
        if tee is not None:
            sys.stdout = tee.stdout
            tee.close()
        return 1
    registry_rows = SUITES if selected is None else [
        row for row in SUITES if row[0] in selected]
    # R3314 AC-RCA6: the table's own criterion cell is graded against the suite
    # that owns the number BEFORE the first suite starts. A stale hand edit used
    # to print an old count silently; it now stops the leg by name, and a
    # selected run grades only the rows it was asked to run.
    if not phase_registry(registry_rows):
        print("RUNNER FAIL (registry declarations refused): "
              "aborted before the first suite", flush=True)
        if tee is not None:
            sys.stdout = tee.stdout
            tee.close()
        return 2
    suites = phase_suites(selected)
    # R3319 AC-RCA12: read the three fields by NAME off the named exit. The
    # positional unpack was legal under the R3318 namedtuple yet silent under
    # a swap, so this line obeys _fields instead of restating its order.
    green_n, rows_n, total_n = suites.green, suites.rows, suites.criteria
    # R3316 AC-RCA10: a green suite whose own published fraction disagrees
    # with the table cell is drift, so the leg is not green even though every
    # suite exited 0.
    suites_ok = suites.green == suites.rows and not RUNTIME_CRIT_DRIFT
    if selected is None:
        tmp = tempfile.mkdtemp(prefix="reconcile-all-")
        try:
            phase_reconcile(tmp)
            phase_pay_reconcile(tmp)
            phase_member_reconcile(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        reclaim = sweep_run_worlds(t0)
        if reclaim is not None:
            print("TMP RECLAIM candidates=%d removed=%d busy=%d failed=%d "
                  "reclaimed=%.2f MiB"
                  % (reclaim["candidates"], reclaim["removed"],
                     reclaim["busy_skipped"], reclaim["failed"],
                     reclaim["mib"]), flush=True)
    if selected is not None:
        # R3313 AC-RCA4: a selected run proves only the selected rows, so it
        # may never publish the full-battery PASS sentence.
        if FAILS == 0 and suites_ok:
            print("RUNNER PARTIAL (selected %d/%d green, criteria=%d, "
                  "full battery NOT proven, %.1fs)"
                  % (green_n, rows_n, total_n, time.time() - t0), flush=True)
            code = 0
        else:
            print("RUNNER FAIL (%d failed assertions, selected %d/%d green)"
                  % (FAILS, green_n, rows_n), flush=True)
            code = 1
    elif FAILS == 0 and suites_ok:
        print("RUNNER PASS (%d/%d suites green, reconcile controls 7/7, %.1fs)"
              % (len(SUITES), len(SUITES), time.time() - t0), flush=True)
        code = 0
    else:
        print("RUNNER FAIL (%d failed assertions)" % FAILS, flush=True)
        code = 1
    if tee is not None:
        sys.stdout = tee.stdout
        tee.close()
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
