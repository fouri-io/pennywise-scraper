"""Spirit Halloween animatronic watcher.

Polls Spirit Halloween's search for configured target products (e.g. a
Pennywise animatronic) and sends an ntfy push the first time a new match
appears, reporting whether it's actually in stock.

Runtime model mirrors the sibling `golfbot` project: a single long-running
process self-schedules with APScheduler and is kept awake under `caffeinate -i`.
"""

__version__ = "0.1.0"
