"""One event loop for all of a file's tests. asyncio.run() makes one for each call, and on Windows each opens two sockets that
stay in use for two minutes after: a few runs of the driver tests used up the machine's ports, and the next one hung."""
import asyncio
import atexit

_RUNNER = asyncio.Runner()
atexit.register(_RUNNER.close)
run = _RUNNER.run
