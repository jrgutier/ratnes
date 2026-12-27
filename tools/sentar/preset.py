"""Convenience defaults for the digital recordings described in recordings.md."""
from __future__ import annotations

CARTS = ("smb", "smb-combo", "smb-combo-stream")
RUNNING = ".,R,B,RB,BA,RBA,DB,RDB,DBA,RDBA,LBA,LB"


def settings(options):
    """Supply ordinary CLI defaults. Never choose a cartridge or read the input display."""
    combo = options.preset == "smb-combo"
    dual = options.preset in ("smb-combo", "smb-combo-stream")
    values = dict(fps=0, metric="luma", pixel_limit=48, bad_lines=1, progress=250,
                  pads=RUNNING + (",RD,RDA,RA,A,D" if combo else ""))
    if not options.raw:
        values.update(scale_filter="neighbor", overscan=0 if combo else 8)
    if not options.ignore:
        if not combo:
            values["ignore"] = [(0, 0, 256, 64)]
        elif not options.check_display:
            values["ignore"] = [(0, 216, 48, 24)]
    if options.candidate:
        return values
    values.update(track=38, rewind=160, rescue=24, rescue_window=12 if combo else 10,
                  keep_prefix=True, lookahead=4, lookback=3072,
                  max_trials=750000 if options.preset == "smb-combo-stream" else 390000)
    if options.mapping:
        return values
    values["jitter"] = 40
    if options.prefix or options.boot or options.start is not None:
        return values
    values["boot"] = ".:12,T:6,.:155,T:3,.:260,T:4,.:162" if dual else ".:40,T,.:154"
    values["fit_menu"] = 25 if combo else 60
    if (options.sync or not options.skip) and not options.lead:
        values["sync"] = 900 if combo else 1800
        if options.preset == "smb-combo-stream":
            values["menu_cues"] = True
        if not (combo or options.raw or options.corners or options.crop):
            values["crop"] = "sync"
    return values


def parse(parser, argv):
    opts = parser.parse_args(argv)
    if opts.preset:
        if opts.display or opts.backtrack is not None or opts.exhaustive is not None:
            parser.error("--preset supplies tracking or candidate defaults, omit it for other search modes")
        parser.set_defaults(**settings(opts))
        opts = parser.parse_args(argv)
        if not opts.rescue and not any(s.split("=")[0] == "--rescue-window" for s in argv):
            opts.rescue_window = 16
    return opts
