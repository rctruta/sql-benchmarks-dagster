import os
import shutil
import tempfile
import time
from .constants import ROOT_DIR, DATA_DIR, RESULTS_DIR, VIOLATIONS_DIR, REPORTS_DIR
from .utils.integrity_monitor import IntegrityMonitor

class IsolationHarness:
    """
    Provides a 'Clean Room' for experiment execution.
    Redirects all file outputs to a scratchpad to prevent state contamination.
    """
    
    def __init__(self, experiment_id: str, *, persistent_resume: bool = False):
        self.experiment_id = experiment_id
        self.persistent_resume = bool(persistent_resume)
        self.scratchpad_root = None
        self._monitor = None
        
    def provision(self) -> dict:
        """Creates (or reuses when resuming) the scratchpad and returns redirection env."""
        if self.persistent_resume:
            self.scratchpad_root = os.path.join(
                tempfile.gettempdir(), f"sb_resume_{self.experiment_id}"
            )
            os.makedirs(self.scratchpad_root, exist_ok=True)
        else:
            self.scratchpad_root = tempfile.mkdtemp(prefix=f"sb_{self.experiment_id}_")
        
        # Create standard layout inside scratchpad
        paths = {
            "SB_DATA_DIR": os.path.join(self.scratchpad_root, "data"),
            "SB_RESULTS_DIR": os.path.join(self.scratchpad_root, "results"),
            "SB_VIOLATIONS_DIR": os.path.join(self.scratchpad_root, "violations"),
            "SB_REPORTS_DIR": os.path.join(self.scratchpad_root, "reports"),
            "SCRATCHPAD_ROOT": self.scratchpad_root
        }
        
        for p in paths.values():
            os.makedirs(p, exist_ok=True)
            
        # Ensure critical subdirectories exist
        os.makedirs(os.path.join(paths["SB_DATA_DIR"], "staging"), exist_ok=True)
        os.makedirs(os.path.join(paths["SB_DATA_DIR"], "duckdb"), exist_ok=True)
        os.makedirs(os.path.join(paths["SB_RESULTS_DIR"], "fragments"), exist_ok=True)

        # Snapshot the package source NOW: if any code changes while the
        # experiment runs, the Experiment ID no longer describes what ran.
        from .constants import PACKAGE_DIR
        self._monitor = IntegrityMonitor(PACKAGE_DIR)

        return paths

    def check_integrity(self) -> list:
        """
        Compares the package source against the snapshot taken at provision().
        Returns drift entries (MODIFIED/ADDED/DELETED) — any code change during
        an experiment invalidates the run, because the Experiment ID was
        computed from the code as it stood at submission.

        History note: a previous implementation here only inspected a
        sentinel file named secure_pill.txt (planted by its own test) and
        could never detect real tampering. Replaced with the IntegrityMonitor
        snapshot mechanism this docstring's promises always implied.
        """
        if self._monitor is None:
            return []
        return self._monitor.check_drift()

    def cleanup(self):
        """Removes the scratchpad — and ONLY a scratchpad.

        Guarded after a historical incident: a miscomputed path turned a
        cleanup into a recursive deletion of real work ("brilliant
        amnesia"). rmtree here refuses any path that is not a genuine
        sb_-prefixed directory under the system temp dir. Refusal is loud;
        a leaked scratchpad is recoverable, a deleted repo is not.
        """
        if not self.scratchpad_root:
            return
        real = os.path.realpath(self.scratchpad_root)
        tmp_root = os.path.realpath(tempfile.gettempdir())
        if not (real.startswith(tmp_root + os.sep)
                and os.path.basename(real).startswith("sb_")):
            print(f"[CRITICAL] cleanup() refused: '{real}' is not a temp scratchpad. "
                  f"Leaving it untouched.")
            return
        if os.path.exists(real):
            # Wait a beat for any lagging file handles
            time.sleep(0.1)
            shutil.rmtree(real)
