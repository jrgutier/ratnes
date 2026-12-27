"""The command line: arguments in, text or JSON out, and the exit code."""
import argparse
import json
import os
import shutil
import sys
import tempfile
import traceback

from . import category as categories
from . import claims, comparison, lag, movies, phases, regions, retime, shift, splice, trials, trim, verdict
from .emulator import Emulator, Unjudged

# How many broken rules, or other findings of one kind, the text output lists. JSON has all.
LISTED = 20


class UsageError(Exception):
    """Something to put right before there can be a verdict."""


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        for path in files_to_read(args):
            check_readable(path)
        emulator = Emulator(find_ratnes(args), args.timeout)
        return args.command(emulator, args)
    except (UsageError, categories.CategoryError) as err:
        print("speedrun: %s" % err, file=sys.stderr)
    except Unjudged as err:
        print("speedrun: ratnes could not judge: %s" % err, file=sys.stderr)
    except Exception:
        # Python would exit with 1, which says REJECTED.
        traceback.print_exc()
    return 2


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--ratnes", metavar="PATH", help="the executable (default: $RATNES)")
    common.add_argument("--timeout", metavar="SECONDS", type=positive, default=3600,
                        help="give up on a replay after this long (default: 3600)")
    common.add_argument("--json", action="store_true", help="print JSON")
    top = argparse.ArgumentParser(prog="speedrun", description="Judges speedruns with ratnes: see docs/speedrun.md.")
    commands = top.add_subparsers(dest="name", metavar="COMMAND", required=True)

    one = commands.add_parser("verify", parents=[common], help="judge a run by a category")
    one.set_defaults(command=run_verify)
    one.add_argument("rom", metavar="ROM")
    one.add_argument("movie", metavar="MOVIE")
    one.add_argument("--category", metavar="FILE", required=True)
    one.add_argument("--claim", metavar="TIME", help="m:ss.mmm, seconds, or frames as in 1234f")
    one.add_argument("--tolerance", metavar="FRAMES", type=whole, help="how far off the claim may be (default: 1)")
    receipts = one.add_mutually_exclusive_group()
    receipts.add_argument("--receipt", metavar="FILE", help="write a receipt")
    receipts.add_argument("--check-receipt", metavar="FILE", help="run again and compare with a receipt")

    one = commands.add_parser("phases", parents=[common], help="replay in every power-on state")
    one.set_defaults(command=run_phases)
    one.add_argument("rom", metavar="ROM")
    one.add_argument("movie", metavar="MOVIE")
    one.add_argument("--category", metavar="FILE", required=True)
    one.add_argument("--jobs", metavar="N", type=positive, default=1, help="replays at a time (default: 1)")
    one.add_argument("--all", action="store_true", help="try each RAM fill in each clock phase")

    one = commands.add_parser("compare", parents=[common], help="split times of several movies")
    one.set_defaults(command=run_compare)
    one.add_argument("rom", metavar="ROM")
    one.add_argument("movie", metavar="MOVIE")
    one.add_argument("others", metavar="MOVIE", nargs="+")
    one.add_argument("--category", metavar="FILE", required=True)
    one.add_argument("--breakdown", action="store_true",
                     help="time consecutive splits and compare inputs aligned at each split")
    one.add_argument("--state-at", metavar="SPLIT", action="append", default=[],
                     help="compare the saved console state and RAM at this split (repeatable)")
    one.add_argument("--jobs", metavar="N", type=positive, default=1, help="replays at a time (default: 1)")

    add_edit_commands(commands, common)
    add_lag_commands(commands, common)
    one = commands.add_parser("inputs", parents=[common], help="what is pressed in a movie")
    one.set_defaults(command=run_inputs)
    one.add_argument("movie", metavar="MOVIE")
    one.add_argument("--category", metavar="FILE", help="also check this category's input rules")
    one.add_argument("--presses", action="store_true", help="list the frames on which each button goes down")
    return top


def add_lag_commands(commands, common):
    one = commands.add_parser("lag", parents=[common], help="locate frames without controller reads")
    one.set_defaults(command=run_lag, pads=None, max_lag=None, lag_hint=None)
    one.add_argument("rom", metavar="ROM")
    one.add_argument("movie", metavar="MOVIE")
    one.add_argument("--save-pads", dest="output", metavar="FILE.pad",
                     help="write one pair of inputs per frame with a controller read")
    one = commands.add_parser("align", parents=[common], help="insert blank frames for measured lag")
    one.set_defaults(command=run_lag)
    one.add_argument("rom", metavar="ROM")
    one.add_argument("movie", metavar="TEMPLATE", help="use this movie's header")
    one.add_argument("--pads", required=True, metavar="FILE.pad", help="input on frames with a controller read")
    one.add_argument("--lag-hint", metavar="REPORT.json",
                     help="start with the lag positions from an earlier lag or align report and replay to check")
    one.add_argument("--max-lag", type=whole, default=240, metavar="N",
                     help="stop if more than N blanks are needed (default 240)")
    one.add_argument("--save-movie", dest="output", required=True, metavar="FILE.rnm",
                     help="write the aligned inputs to a new movie, which may be incomplete")


def add_edit_commands(commands, common):
    edit = argparse.ArgumentParser(add_help=False)
    edit.add_argument("rom", metavar="ROM")
    edit.add_argument("movie", metavar="MOVIE")
    edit.add_argument("--category", metavar="FILE", required=True)
    edit.add_argument("--save-best", metavar="FILE.rnm", help="write the verified winner to a new file")
    sweep = argparse.ArgumentParser(add_help=False)
    sweep.add_argument("--jobs", metavar="N", type=positive, default=1, help="replays at a time (default: 1)")
    sweep.add_argument("--tie-break", metavar="SPLIT", help="prefer this split earlier if interval times match")
    sweep.add_argument("--shard", metavar=("INDEX", "COUNT"), type=positive, nargs=2,
                       help="try one of COUNT parts of the search, numbered from 1")
    sweep.add_argument("--trial-dir", metavar="DIR",
                       help="save and reuse completed replays in a trusted directory")
    sweep.add_argument("--screen-at", nargs=2, metavar=("FRAME", "SPLIT"),
                       help="only try edits matching this RAM split at frame end, plus the original")
    one = commands.add_parser("splice", parents=[common, edit, sweep], help="try joining inputs from two movies")
    one.set_defaults(command=run_splice)
    one.add_argument("donor", metavar="DONOR", help="take the remaining frames from this movie")
    one.add_argument("--window", type=whole, nargs=2, metavar=("FIRST", "LAST"), required=True,
                     help="try joining at each frame in this inclusive range")
    cuts = one.add_mutually_exclusive_group()
    cuts.add_argument("--offset", type=int, action="append", metavar="N",
                      help="start the donor N frames ahead of the join (repeatable, default 0)")
    cuts.add_argument("--donor-window", type=whole, nargs=2, metavar=("FIRST", "LAST"),
                      help="search donor frames in this inclusive range with --match-ram")
    one.add_argument("--match-ram", metavar="ADDR[+ADDR...]",
                     help="join only where these hex RAM addresses agree before the next input")
    one = commands.add_parser("retime", parents=[common, edit, sweep], help="delete or repeat whole input frames")
    one.set_defaults(command=run_retime)
    one.add_argument("--window", type=whole, nargs=2, metavar=("FIRST", "LAST"), required=True,
                     help="try each edit contained in this inclusive range")
    one.add_argument("--balance-at", type=whole, metavar="FRAME",
                     help="do the opposite edit at this later input frame to keep the total length")
    change = one.add_mutually_exclusive_group(required=True)
    change.add_argument("--remove", metavar="N", type=positive, help="cut N consecutive input frames")
    change.add_argument("--repeat", metavar="N", type=positive, help="hold one frame for N extra frames")

    one = argparse.ArgumentParser(add_help=False)
    one.add_argument("--pad", type=int, choices=(1, 2), default=1, help="controller (default: 1)")
    one.add_argument("--button", choices=list(movies.BUTTONS), required=True)
    parents = [common, edit, one]

    one = commands.add_parser("shift", parents=parents + [sweep], help="try moving a held button earlier or later")
    one.set_defaults(command=run_shift)
    presses = one.add_mutually_exclusive_group(required=True)
    presses.add_argument("--frame", type=whole, help="any zero-based frame in the press")
    presses.add_argument("--window", type=whole, nargs=2, metavar=("FIRST", "LAST"),
                         help="try each press beginning in this inclusive range, one at a time")
    one.add_argument("--edge", choices=("hold", "press", "release"), default="hold",
                     help="move the whole hold (default), only the press, or only the release")
    one.add_argument("--radius", type=positive, default=3, help="frames either way (default: 3)")

    one = commands.add_parser("trim", parents=parents, help="shorten holds while preserving times and final state")
    one.set_defaults(command=run_trim)
    one.add_argument("--window", type=whole, nargs=2, metavar=("FIRST", "LAST"), required=True,
                     help="select complete holds in this inclusive range")
    one.add_argument("--edge", choices=("both", "press", "release"), default="both",
                     help="which edges to shorten (default: releases then presses)")
    one.add_argument("--radius", type=positive, default=3, help="maximum cut per edge (default: 3)")


def whole(text):
    if not (text.isascii() and text.isdigit()):
        raise argparse.ArgumentTypeError("'%s' is not a whole number" % text)
    return int(text)


def positive(text):
    if whole(text) == 0:
        raise argparse.ArgumentTypeError("must be at least 1")
    return int(text)


def find_ratnes(args):
    path = args.ratnes or os.environ.get("RATNES")
    if not path:
        raise UsageError("give --ratnes PATH or set RATNES")
    return shutil.which(path) or path


def files_to_read(args):
    paths = [getattr(args, "rom", None), args.movie, getattr(args, "donor", None), getattr(args, "pads", None)]
    return [path for path in paths + getattr(args, "others", []) if path]


def check_readable(path):
    try:
        with open(path, "rb"):
            pass
    except OSError as err:
        raise UsageError("cannot read %s: %s" % (path, err.strerror))


def show(value):
    print(json.dumps(value, indent=2))


# verify

def run_verify(emulator, args):
    category = categories.load(args.category)
    if args.check_receipt:
        return check_receipt(emulator, args, category)
    if args.claim is not None:
        try:
            claims.parse(args.claim)
        except ValueError as err:
            raise UsageError(str(err))
    receipt = verdict.verify(emulator, args.rom, args.movie, category, args.claim,
                             1 if args.tolerance is None else args.tolerance)
    if args.receipt:
        try:
            with open(args.receipt, "w", encoding="utf-8") as f:
                f.write(json.dumps(receipt, indent=2) + "\n")
        except OSError as err:
            raise UsageError("cannot write the receipt: %s" % err.strerror)
    if args.json:
        show(receipt)
    else:
        print_verdict(receipt)
    return verdict.EXIT[receipt["verdict"]]


def check_receipt(emulator, args, category):
    if args.claim is not None or args.tolerance is not None:
        raise UsageError("--check-receipt takes the claim and the tolerance from the receipt")
    try:
        recorded = verdict.read_receipt(args.check_receipt)
    except OSError as err:
        raise UsageError("cannot read the receipt: %s" % err.strerror)
    except ValueError as err:
        raise UsageError("this is not a receipt that can be checked: %s" % err)
    now = verdict.verify(emulator, args.rom, args.movie, category, recorded["claim"], recorded["tolerance-frames"])
    changed = verdict.differences(recorded, now)
    if args.json:
        show({"matches": not changed, "now": now,
              "differences": [{"value": path, "receipt": old, "now": new} for path, old, new in changed]})
    else:
        print_check(changed)
        print_verdict(now)
    if changed and now["verdict"] != verdict.INCONCLUSIVE:
        return 1
    return verdict.EXIT[now["verdict"]]


def print_check(changed):
    if not changed:
        print("RECEIPT MATCHES: this replay gave every value in it.")
        return
    print("RECEIPT DIFFERS in %s:" % claims.plural(len(changed), "value"))
    for path, old, new in changed[:LISTED]:
        print("  %s: the receipt has %s, this replay gave %s" % (path, cut(old), cut(new)))
    print_rest(changed)
    if {path for path, _, _ in changed} <= {"executable-sha256", "ratnes-version"}:
        print("Only the executable is another one. It gave the same results.")


def cut(value):
    if value is None:
        return "nothing"
    return value if len(value) <= 100 else value[:100] + "..."


def print_rest(found):
    if len(found) > LISTED:
        print("  and %d more (--json has them all)" % (len(found) - LISTED))


def print_verdict(receipt):
    print("%s: %s" % (receipt["verdict"], receipt["category"]))
    interval = receipt["interval"]
    if interval:
        print("time: %s, %s, exactly %s s, from '%s' to '%s'" % (
            interval["time"], claims.plural(interval["frames"], "frame"),
            "%(numerator)d/%(denominator)d" % interval["seconds"], interval["from"], interval["to"]))
    for reason in receipt["reasons"]:
        print("%s: %s" % (reason["result"], reason["text"]))
    violations = receipt["input-violations"] or []
    print_violations(violations)
    for note in receipt["notes"]:
        print("note: %s" % note)
    for result in (verdict.PASSED, verdict.NOT_JUDGED):
        names = [name for name, each in receipt["checks"].items() if each == result]
        if names:
            print("checks %s: %s" % (result, ", ".join(names)))


def print_violations(violations):
    for each in violations[:LISTED]:
        print("  %s: %s" % (span_text(each["frame"], each["last-frame"]), each["text"]))
    print_rest(violations)


def span_text(first, last):
    return "frame %d" % first if first == last else "frames %d to %d" % (first, last)


# phases

def run_phases(emulator, args):
    category = categories.load(args.category)
    report = phases.phases(emulator, args.rom, args.movie, category, args.jobs, args.all)
    count = report["count"]
    if args.json:
        show(report)
    else:
        print_phases(report)
    if count[phases.NOT_JUDGED]:
        return 2
    return 1 if count[phases.NOT_REACHED] else 0


def print_phases(report):
    rows, count = report["states"], report["count"]
    print("  %-8s %9s %10s %9s  %s" % ("ram", "alignment", "dot-offset", "get-first", "result"))
    for row in rows:
        if row["result"] == phases.REACHED:
            result = "%s, %s" % (row["time"], claims.plural(row["frames"], "frame"))
        else:
            result = "%s: %s" % (row["result"], row["reason"])
        print("%s %-8s %9d %10d %9d  %s" % ("*" if row["recorded"] else " ", row["ram"], row["alignment"],
                                            row["dot_offset"], row["get_first"], result))
    print("* the state that the movie names")
    print("The goal is reached in %d of %d power-on states." % (count[phases.REACHED], len(rows)))
    if count[phases.NOT_JUDGED]:
        print("%d could not be judged." % count[phases.NOT_JUDGED])
    frames = [row["frames"] for row in rows if row["result"] == phases.REACHED]
    for each in sorted(set(frames)):
        print("  in %s: %s" % (claims.plural(each, "frame"), claims.plural(frames.count(each), "state")))


# Movie edits

def run_lag(emulator, args):
    if args.pads is not None and not args.output.endswith(".rnm"):
        raise UsageError("--save-movie needs a new .rnm file")
    try:
        report = lag.analyze(emulator, args.rom, args.movie, pads=args.pads, max_lag=args.max_lag,
                             save=args.output, hint=args.lag_hint)
    except (movies.MovieError, OSError) as err:
        raise UsageError(str(err))
    if args.json:
        show(report)
    else:
        print("%d frames, %d with a controller read, %d lag." %
              (report["frames"], report["records"], report["lag"]))
        if report["lag"]:
            print("Lag on frames " + ", ".join(map(str, report["lag-frames"])))
        if args.pads is not None:
            print("Saved the aligned movie. Use verify to judge the run.")
    return 0


def run_shift(emulator, args):
    return run_sweep(emulator, args, shift.search, pad=args.pad, button=args.button, frame=args.frame,
                     radius=args.radius, edge=args.edge)


def run_retime(emulator, args):
    delta = -args.remove if args.remove else args.repeat
    return run_sweep(emulator, args, retime.search, delta=delta, balance=args.balance_at)


def run_splice(emulator, args):
    return run_sweep(emulator, args, splice.search, donor=args.donor, offsets=args.offset,
                     donor_window=args.donor_window, match_ram=args.match_ram)


def run_sweep(emulator, args, search, **options):
    category = categories.load(args.category)
    if args.save_best is not None and not args.save_best.endswith(".rnm"):
        raise UsageError("--save-best needs a new .rnm file")
    try:
        store = trials.Store(args.trial_dir, emulator, args.rom, category) if args.trial_dir else None
        report = search(emulator, args.rom, args.movie, category, window=args.window, jobs=args.jobs,
                        tie=args.tie_break, save=args.save_best, store=store, shard=args.shard,
                        screen=args.screen_at, **options)
    except (movies.MovieError, OSError) as err:
        raise UsageError(str(err))
    if args.json:
        show(report)
    else:
        print_shift(report)
    return verdict.EXIT[report["verdict"]]


def print_shift(report):
    edits = len(report["trials"]) - 1
    if "shard" in report:
        print("Shard {index} of {count}. Results cover only this part of {total-edits} edits.".format(
            **report["shard"]))
    if "reused" in report:
        print("Reused %d trial records." % report["reused"])
    if "screen" in report:
        edits = report["screen"]["edits"]
        print("At frame {frame}, {matched} of {edits} edits matched {split}. "
              "Only these edits and the original enter the ranking.".format(**report["screen"]))
    if "match-ram" in report:
        print("RAM matched at %d of %d boundary pairs." % (report["eligible"], report["pairs"]))
    if "donor" in report:
        print("Joining with %s at %d eligible positions (%d distinct edits)." %
              (report["donor"], report["eligible"], edits))
    elif "delta" in report:
        print("Trying %+d input frames at %d eligible positions (%d distinct edits)." %
              (report["delta"], report["eligible"], edits))
        if report["balance-at"] is not None:
            print("Balancing at original frame %d." % report["balance-at"])
    elif report["window"]:
        print("Controller %d, button %s. Trying %s, one at a time." % (
            report["pad"], report["button"], claims.plural(len(report["holds"]), "hold")))
    else:
        print("Controller %d holds %s on %s." % (report["pad"], report["button"],
                                                span_text(report["begin"], report["stop"] - 1)))
    if report.get("edge", "hold") != "hold":
        print("Moving only the %s." % report["edge"])
    for row in report["trials"]:
        detail = row["verdict"]
        if row["frames"] is not None:
            detail += "  %df  %d master clocks  %s" % (row["frames"], row["master"], row["time"])
        if row["tie-master"] is not None:
            detail += "  %s at +%d clocks" % (report["tie-break"], row["tie-master"])
        prefix = ""
        if report["window"]:
            prefix = "original  " if row["begin"] is None else "frame %d  " % row["begin"]
        print("%s%+4d  %s" % (prefix, row["offset"], detail))
        for reason in row["reasons"]:
            print("      " + reason["text"])
    if report["best"] is None:
        print("No winner (%s)." % report["verdict"])
        return
    best = report["best"]
    if "donor" in report and best["begin"] is not None:
        print("Best join at frame %d with donor frame %d" % (best["begin"], best["stop"]))
    elif report["window"] and best["offset"] == 0:
        print("The original movie wins.")
    elif "delta" in report:
        print("Best change %+d input frames at frame %d" % (best["offset"], best["begin"]))
    elif report["window"]:
        print("Best offset %+d for the press at frame %d" % (best["offset"], best["begin"]))
    else:
        print("Best offset %+d" % best["offset"])
    if report["saved-frames"] is not None:
        print("Change from original  %+df  %+d master clocks" % (-report["saved-frames"], -report["saved-master"]))


def run_trim(emulator, args):
    if args.save_best is not None and not args.save_best.endswith(".rnm"):
        raise UsageError("--save-best needs a new .rnm file")
    category = categories.load(args.category)
    try:
        report = trim.search(emulator, args.rom, args.movie, category, pad=args.pad, button=args.button,
                             window=args.window, radius=args.radius, edge=args.edge, save=args.save_best)
    except (movies.MovieError, OSError) as err:
        raise UsageError(str(err))
    if args.json:
        show(report)
    elif report["best"]:
        print("Removed %s of holding %s on controller %d in %s." % (
            claims.plural(len(report["removed"]), "frame"), args.button, args.pad,
            claims.plural(report["trials"], "trial")))
        print("VERIFIED  Split times and final state match the original.")
    else:
        print(report["verdict"])
        for reason in report["reasons"]:
            print("  " + reason["text"])
    return verdict.EXIT[report["verdict"]]


# compare

def run_compare(emulator, args):
    category = categories.load(args.category)
    paths = [args.movie] + args.others
    for name in args.state_at:
        if name not in category.splits:
            raise UsageError("unknown split '%s'" % name)
    rows = comparison.compare(emulator, args.rom, paths, category, breakdown=args.breakdown, jobs=args.jobs,
                              state_at=args.state_at)
    names = [os.path.basename(path) for path in paths]
    if args.json:
        show({"category": category.name, "movies": [dict(row, name=name) for name, row in zip(names, rows)]})
    else:
        print_comparison(category, names, rows)
        if args.breakdown:
            print_segments(rows)
        if args.state_at:
            print_states(rows)
    return 2 if any(row["problem"] or row.get("state-problem") for row in rows) else 0


def print_states(rows):
    print("Saved console states at split boundaries")
    for number, row in enumerate(rows, 1):
        if row["problem"]:
            continue
        if row["state-problem"]:
            print("  Movie %d  %s" % (number, row["state-problem"]))
            continue
        for name, state in row["states"].items():
            label = "  Movie %d  %s" % (number, name)
            if state is None:
                print(label + "  split missing")
                continue
            print("%s  boundary %d  SHA-256 %s" % (label, state["boundary"], state["sha256"]))
            sections, changes = state["different-sections"], state["ram-differences"]
            if sections is None:
                if number > 1:
                    print("    No comparable state for movie 1.")
            elif not sections:
                print("    Same state as movie 1.")
            else:
                print("    Different sections  %s" % ", ".join(sections))
                print("    RAM differences from movie 1  %s" % claims.plural(len(changes), "byte"))
                for change in changes[:12]:
                    print("    $%(address)04X  $%(first)02X -> $%(this)02X" % change)
                if len(changes) > 12:
                    print("    See --json for all RAM differences.")


def print_comparison(category, names, rows):
    for number, (name, row) in enumerate(zip(names, rows), 1):
        print("%d: %s%s" % (number, name, " (not replayed: %s)" % row["problem"] if row["problem"] else ""))
    print("Times since '%s', and how much later than in movie 1:" % category.start)
    width = max(len(name) for name in category.splits)
    print("  ".join(["%-*s" % (width, "split")] + ["%-37s" % number for number in range(1, len(rows) + 1)]).rstrip())
    for split in category.splits:
        cells = [split_text(row, split) for row in rows]
        print("  ".join(["%-*s" % (width, split)] + ["%-37s" % cell for cell in cells]).rstrip())
    for number, row in enumerate(rows[1:], 2):
        print(input_text(number, row))


def split_text(row, split):
    found = row["splits"] and row["splits"][split]
    if not found:
        return "-"
    since = found["since-start"]
    if since is None:
        return "on frame %d" % found["frame"]
    hz = regions.HZ[row["region"]]
    text = "%s %df" % (claims.clock(since["master"] / hz), since["frames"])
    difference = row.get("difference", {}).get(split)
    if difference is None:
        return text
    seconds = difference["master"] / hz
    return "%s (%s%s %+df)" % (text, "+" if seconds >= 0 else "", claims.clock(seconds), difference["frames"])


def input_text(number, row):
    if row["input"] is None:
        return "Movie %d's input was not compared." % number
    if row["input"] == "differs":
        found = row["first-different-input"]
        return "Movie %d's input first differs on frame %d: %s in movie 1, %s in movie %d." % (
            number, found["frame"], found["first"], found["this"], number)
    if row["input"] == "same":
        return "Movie %d has the same input as movie 1." % number
    return "Movie %d has the same input as movie 1 for as long as both last, and is %s." % (number, row["input"])


def print_segments(rows):
    print("Time between consecutive splits. Negative differences are faster than movie 1.")
    for number, row in enumerate(rows, 1):
        if row["segments"] is None:
            continue
        print("Movie %d" % number)
        for part in row["segments"]:
            label = "  %s -> %s" % (part["from"], part["to"])
            if part["problem"]:
                print(label, part["problem"])
                continue
            label += "  %df  %d ticks" % (part["frames"], part["master"])
            diff = part["difference"]
            if diff is None:
                print(label, "(no comparable segment)" if number > 1 else "")
                continue
            ranges = part["input-ranges"]
            print("%s  (%+df, %+d ticks)  %s" % (label, diff["frames"], diff["master"],
                  claims.plural(len(ranges), "input range") if ranges else "same inputs"))
            for change in ranges[:LISTED]:
                print("    " + range_text(change))
            if len(ranges) > LISTED:
                print("    %d more ranges in --json" % (len(ranges) - LISTED))


def range_text(change):
    def span(which):
        start = change[which]
        if start is None:
            return "absent"
        if change["frames"] == 1:
            return str(start)
        return "%d-%d" % (start, start + change["frames"] - 1)

    text = "at +%d  movie 1 frames %s, here %s" % (change["offset"], span("first"), span("this"))
    if "first-input" in change:
        text += "  (%s vs %s at the start)" % (change["first-input"], change["this-input"])
    return text


# inputs

def run_inputs(emulator, args):
    category = categories.load(args.category) if args.category else None
    with tempfile.TemporaryDirectory(prefix="ratnes_speedrun_") as folder:
        try:
            movie = movies.parse(emulator.canonical_movie(args.movie, folder))
        except movies.MovieError as err:
            raise UsageError(str(err))
    report = describe_inputs(movie, category, args.presses)
    if args.json:
        show(report)
    else:
        print_inputs(report)
    return 1 if report["violations"] else 0


def describe_inputs(movie, category, presses=False):
    starts, end = movies.guessed_starts(movie)
    frames = movies.timeline(movie, starts, end)
    down = movies.presses(frames)
    buttons = {}
    for pad in range(2):
        for button, pressed in down[pad].items():
            if pressed:
                key = "%d%s" % (pad + 1, button)
                buttons[key] = {"presses": len(pressed),
                                "most-in-a-second": movies.most_in_a_second(pressed, movie.region)}
                if presses:
                    buttons[key]["press-frames"] = pressed
    return {
        "region": movie.region,
        "frames": len(frames),
        "frames-are-exact": not movie.events,
        "buttons": buttons,
        "opposite-directions": [{"controller": pad, "buttons": one + other, "frame": first, "last-frame": last}
                                for pad, one, other, first, last in movies.opposites(frames)],
        "controller-2-frames": sum(last - first + 1 for first, last in movies.used(frames, 1)),
        "resets": [{"frame": k, "what": what} for k, what in movies.resets(frames)],
        "changes-inside-frames": len(movies.changes_inside(frames)),
        "disk-or-coin-commands": sum(frame.other for frame in movie.frames),
        "last-input": movies.last_input(frames),
        "violations": movies.violations(frames, category, movie.region) if category else None,
    }


def print_inputs(report):
    print("%s, %s" % (claims.plural(report["frames"], "frame"), report["region"]))
    if not report["frames-are-exact"]:
        print("This movie changes input on CPU cycles. Without a replay the frames below are estimates.")
    print("button    presses  most in a second")
    for button, found in report["buttons"].items():
        name = "%s %s" % (button[0], movies.NAMES[button[1]])
        print("%-8s  %7d  %16d" % (name, found["presses"], found["most-in-a-second"]))
        if "press-frames" in found:
            print("  frames " + ", ".join(map(str, found["press-frames"])))
    print("opposite directions: %s" % listed(
        "%s and %s on controller %d, %s" % (movies.NAMES[each["buttons"][0]], movies.NAMES[each["buttons"][1]],
                                            each["controller"], span_text(each["frame"], each["last-frame"]))
        for each in report["opposite-directions"]))
    print("controller 2: %s" % ("used on " + claims.plural(report["controller-2-frames"], "frame")
                                if report["controller-2-frames"] else "none"))
    print("resets: %s" % listed("%s on frame %d" % (each["what"], each["frame"]) for each in report["resets"]))
    print("input changes inside a frame: %d" % report["changes-inside-frames"])
    if report["disk-or-coin-commands"]:
        print("disk or coin commands: %d" % report["disk-or-coin-commands"])
    print("last input: %s" % ("none" if report["last-input"] is None else "frame %d" % report["last-input"]))
    if report["violations"] is not None:
        print("rules broken: %d" % len(report["violations"]))
        print_violations(report["violations"])


def listed(items):
    items = list(items)
    more = "; and %d more" % (len(items) - LISTED) if len(items) > LISTED else ""
    return "; ".join(items[:LISTED]) + more if items else "none"
