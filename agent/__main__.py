"""Entry point so the agent can run as ``python -m agent``.

The agent modules still use flat imports (``from activity_monitor import ...``);
Phase 2 splits the agent into service/helper packages. Until then this shim
puts the package directory on ``sys.path`` and runs ``agent.py`` as __main__,
so ``python -m agent --dev --server http://localhost:8000`` works from the
repo root without installing anything.
"""
import os
import runpy
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

runpy.run_path(os.path.join(_HERE, "agent.py"), run_name="__main__")
