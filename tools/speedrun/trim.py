"""Try shortening button presses while retaining a complete verification receipt."""
from . import movies, shift, verdict


def shortened(lines, positions, pad, button, removed):
    changed = lines.copy()
    column = movies.BUTTONS.index(button)
    for frame in removed:
        i = positions[frame]
        fields = lines[i].split(" ")
        buttons = list(fields[pad + 1])
        buttons[column] = "."
        fields[pad + 1] = "".join(buttons)
        changed[i] = " ".join(fields)
    return "\n".join(changed).encode("utf-8")


def proposals(holds, removed, radius, edge):
    """Each tuple is ordered from the outermost frame inward. Leave a frame held."""
    for start, stop in holds:
        while start in removed:
            start += 1
        while stop - 1 in removed:
            stop -= 1
        count = min(radius, stop - start - 1)
        if count > 0:
            if edge == "release":
                yield tuple(range(stop - 1, stop - count - 1, -1))
            else:
                yield tuple(range(start, start + count))


def smaller(group):
    """Retry failed groups in halves, or retry a single edge with a shorter cut."""
    if len(group) > 1:
        mid = len(group) // 2
        return [group[mid:], group[:mid]]
    if len(group[0]) > 1:
        return [[group[0][:-1]]]
    return []


def search(emulator, rom, movie, category, *, pad, button, window, radius, edge, save):
    frames, lines, positions = shift.editable_movie(emulator, movie, "trim")
    candidates = shift.selections(frames, pad, button, None, window, 1, "hold")
    holds = [(a, b) for a, b, _ in candidates if b <= window[1] + 1]
    if not holds:
        raise movies.MovieError("no complete hold in the window")

    def attempt(removed):
        data = shortened(lines, positions, pad, button, removed)
        return shift.judge(emulator, rom, data, category)

    original = attempt(set())
    report = {"category": category.name, "pad": pad, "button": button, "window": window,
              "edge": edge, "radius": radius, "original": original["movie-sha256"],
              "trials": 0, "removed": [], "verdict": original["verdict"], "best": None,
              "reasons": original["reasons"]}
    if original["verdict"] != verdict.VERIFIED:
        return report
    removed = set()
    winner = original
    for side in ["release", "press"] if edge == "both" else [edge]:
        groups = list(proposals(holds, removed, radius, side))
        pending = [groups] if groups else []
        while pending:
            group = pending.pop()
            trial = removed.union(*group)
            receipt = attempt(trial)
            report["trials"] += 1
            if receipt["verdict"] == verdict.INCONCLUSIVE:
                report.update(verdict=verdict.INCONCLUSIVE, reasons=receipt["reasons"])
                return report
            # Every proposed combination is judged from power-on. Individual successes
            # do not imply their combination has the same effect.
            differences = verdict.differences(original, receipt)
            if [path for path, _, _ in differences] == ["movie-sha256"]:
                winner, removed = receipt, trial
            else:
                pending.extend(smaller(group))
    report.update(removed=sorted(removed), best=winner)
    if save:
        shift.save_verified(save, shortened(lines, positions, pad, button, removed), winner)
    return report
