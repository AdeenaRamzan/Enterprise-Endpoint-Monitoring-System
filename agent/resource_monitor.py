"""
Agent Resource Monitor.

Periodically samples CPU and RAM usage of the CyberMonitor agent processes.
Logs warnings when resource budgets are exceeded.

Targets (from PRODUCT_PLAN):
- Idle CPU < 2%
- RAM < 150 MB combined (service + helper)
"""

import os
import threading
import time

try:
    import psutil
    _HAS_PSUTIL = True
except ImportError:
    _HAS_PSUTIL = False


CPU_BUDGET_PERCENT = 2.0
RAM_BUDGET_MB = 150.0
SAMPLE_INTERVAL_SECONDS = 60


class ResourceMonitor:
    """Samples agent process resource usage and logs budget violations."""

    def __init__(
        self,
        cpu_budget: float = CPU_BUDGET_PERCENT,
        ram_budget_mb: float = RAM_BUDGET_MB,
        interval: int = SAMPLE_INTERVAL_SECONDS,
    ):
        self.cpu_budget = cpu_budget
        self.ram_budget_mb = ram_budget_mb
        self.interval = interval
        self.running = False
        self._thread: threading.Thread | None = None
        self._process: psutil.Process | None = None

    def start(self) -> None:
        if not _HAS_PSUTIL:
            print("[resource-monitor] psutil not available — skipping resource monitoring")
            return

        self.running = True
        self._process = psutil.Process(os.getpid())
        self._thread = threading.Thread(
            target=self._monitor_loop,
            daemon=True,
            name="ResourceMonitor",
        )
        self._thread.start()
        print(f"[resource-monitor] Started (CPU budget={self.cpu_budget}%, RAM budget={self.ram_budget_mb}MB)")

    def _monitor_loop(self) -> None:
        # Prime the CPU measurement (first call always returns 0.0)
        if self._process:
            self._process.cpu_percent(interval=None)

        while self.running:
            try:
                time.sleep(self.interval)
                if not self.running:
                    break
                self._sample()
            except Exception as e:
                print(f"[resource-monitor] Sample error: {e}")

    def _sample(self) -> dict:
        """Take a single resource sample and log violations."""
        if not self._process:
            return {}

        try:
            cpu = self._process.cpu_percent(interval=1.0)
            mem_info = self._process.memory_info()
            ram_mb = mem_info.rss / (1024 * 1024)

            # Include child processes (cm-helper if launched as subprocess)
            children = self._process.children(recursive=True)
            for child in children:
                try:
                    cpu += child.cpu_percent(interval=None)
                    ram_mb += child.memory_info().rss / (1024 * 1024)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

            sample = {
                "cpu_percent": round(cpu, 2),
                "ram_mb": round(ram_mb, 2),
                "pid": self._process.pid,
                "children": len(children),
            }

            if cpu > self.cpu_budget:
                print(
                    f"[resource-monitor] WARNING: CPU {cpu:.1f}% exceeds "
                    f"budget {self.cpu_budget}%"
                )

            if ram_mb > self.ram_budget_mb:
                print(
                    f"[resource-monitor] WARNING: RAM {ram_mb:.1f}MB exceeds "
                    f"budget {self.ram_budget_mb}MB"
                )

            return sample

        except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
            print(f"[resource-monitor] Process access error: {e}")
            return {}

    def get_snapshot(self) -> dict:
        """Get a single resource snapshot on demand."""
        if not _HAS_PSUTIL or not self._process:
            return {"error": "psutil not available"}
        return self._sample()

    def stop(self) -> None:
        self.running = False
