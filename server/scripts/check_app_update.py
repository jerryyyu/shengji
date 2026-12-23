#!/usr/bin/env python3
"""Whether an app version can be downloaded in every country that sells the
app: run it before setting ``APP_UPDATE`` (``shengji/api/app_update.py``).

    python3 server/scripts/check_app_update.py 1.0.8

It asks Apple's public lookup for each App Store country and prints the setting
to use. Exit 0: every country that sells the app has the version, or a newer
one, on one oldest iOS. Exit 1: some do not yet, or did not answer. Apple's
stores catch up over some hours, and its answers may be a day old, so run it
again the day after a release.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from collections.abc import Callable
from typing import Any

APP_ID = "6833598710"
COUNTRIES = (
    "ae af ag ai al am ao ar at au az ba bb be bf bg bh bj bm bn bo br bs bt bw by bz ca cd cg ch ci cl cm cn co cr "
    "cv cy cz de dk dm do dz ec ee eg es fi fj fm fr ga gb gd ge gh gm gr gt gw gy hk hn hr hu id ie il in iq is it "
    "jm jo jp ke kg kh kn kr kw ky kz la lb lc lk lr lt lu lv ly ma md me mg mk ml mm mn mo mr ms mt mu mv mw mx my "
    "mz na ne ng ni nl no np nr nz om pa pe pg ph pk pl pt pw py qa ro rs ru rw sa sb sc se sg si sk sl sn sr st sv "
    "sz tc td th tj tm tn to tr tt tw tz ua ug us uy uz vc ve vg vn vu xk ye za zm zw")


def parts(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in f"{version}.0.0".split(".")[:3])


def lookup(country: str) -> dict[str, Any] | None:
    """The app's entry in one country's store; None where it is not sold."""
    url = f"https://itunes.apple.com/lookup?id={APP_ID}&country={country}"
    with urllib.request.urlopen(url, timeout=20) as answer:
        results = json.load(answer)["results"]
    return results[0] if results else None


def check(version: str, ask: Callable[[str], dict[str, Any] | None], pause: float = 0.2) -> tuple[bool, list[str]]:
    """Whether every country that sells the app has ``version``, and what to print."""
    sold, behind, silent, oldest = 0, [], [], set()
    for country in COUNTRIES.split():
        try:
            entry = ask(country)
        except (OSError, ValueError, KeyError) as exc:
            silent.append(f"{country} ({type(exc).__name__})")
            continue
        finally:
            time.sleep(pause)
        if entry is None:
            continue
        sold += 1
        if parts(entry["version"]) < parts(version):
            behind.append(f"{country} ({entry['version']})")
        else:
            oldest.add(entry["minimumOsVersion"])
    lines = [f"{sold} countries sell the app"]
    lines += [f"not there yet: {', '.join(behind)}"] if behind else []
    lines += [f"no answer: {', '.join(silent)}"] if silent else []
    ok = sold > 0 and not behind and not silent and len(oldest) == 1
    return ok, [*lines, f"APP_UPDATE={version}:{oldest.pop()}" if ok else "do not set APP_UPDATE yet"]


if __name__ == "__main__":
    good, report = check(sys.argv[1], lookup)
    print("\n".join(report))
    sys.exit(0 if good else 1)
