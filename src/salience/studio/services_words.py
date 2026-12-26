"""The words of `content artist`. They stand apart from what does the work, so that no other command waits for it."""

from __future__ import annotations

import argparse
from pathlib import Path

from salience.studio.contracts import Ability

FIRST = """\
What to do first:
  content artist list                       who can be connected, and where to make a key
  content artist connect runway             give a key; it is typed in and never shown
  content artist list runway                its models, with what they cost
  content artist use runway/happywan        it films from now on, where a video may cost something
  content artist use google/voice           it speaks, where a video may cost something
  content artist use google/hearing         it checks what is said, in every video, for a hundredth of a cent or so
  content artist limit 5                    dollars a day at most, for all artists together
  content artist test                       ask whether the keys work; it makes nothing and costs nothing
  content artist portrait "a woman of 28 ..." --to priya.png   somebody for a story, after your yes to the price
  content base story script.txt --spend 9   your own script, with people who speak; --example shows one
  content base make "..." --spend 3         a video that may cost up to $3, after you said yes to its price

Without --spend a video uses only what is free. Whoever you chose for hearing listens all the same: that is a check and no
part of the video, and it counts against the limit of the day.
"""
WORK: dict[str, Ability] = {"films": "shot", "speaks": "voice", "plays": "music", "hears": "ear"}


def add_artist_parser(parser: argparse.ArgumentParser) -> None:
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    parser.epilog = FIRST
    commands = parser.add_subparsers(dest="artist_command", required=True)
    commands.add_parser("status", help="who does what, and what was spent today")
    connect = commands.add_parser("connect", help="give the key of a service")
    connect.add_argument("service")
    forget = commands.add_parser("disconnect", help="forget the key of a service")
    forget.add_argument("service")
    listed = commands.add_parser("list", help="the services, or the models of one with what they cost")
    listed.add_argument("service", nargs="?")
    use = commands.add_parser("use", help="choose who does it: SERVICE/MODEL, or none")
    use.add_argument("model")
    use.add_argument("--for", dest="work", choices=tuple(WORK), help="with none: only this kind of work")
    limit = commands.add_parser("limit", help="the most dollars a day")
    limit.add_argument("dollars", type=float)
    portrait = commands.add_parser("portrait", help="a picture of an invented person, so that they look the same in every shot")
    portrait.add_argument("looks", help="how they look, such as 'a woman of 28 with a long black plait'")
    portrait.add_argument("--to", required=True, type=Path, metavar="FILE", help="where it is put, such as priya.png beside the script")
    commands.add_parser("test", help="ask whether the keys work; nothing is made")
