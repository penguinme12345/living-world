"""Read and run interface for viewers (Step 1). Returns ``livingworld.contracts`` types only.

Viewers may import ``livingworld.contracts`` and ``livingworld.api``, nothing else from the
package. Two entry points:

* :class:`WorldReader`: read-only view of a world directory. Safe to use while another process
  runs the world: events are read live from the log; map and state come from the last save.
* :class:`LiveSession`: in-process driver for one world. It can only advance time (``step``,
  ``run_until``) and save; every read returns contract objects copied from the live state.

Single-threaded and headless: no threads, no wall clock, no servers. Each object belongs to the
thread that created or opened it (it owns a SQLite connection, which refuses calls from other
threads; a lock alone is not enough). A viewer that serves HTTP runs one sim thread that makes
every call and has its request threads hand work to it.
"""

from livingworld.api.live import LiveSession
from livingworld.api.reader import WorldReader

__all__ = ["LiveSession", "WorldReader"]
