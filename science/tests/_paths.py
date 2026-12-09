import os
import sys

SCIENCE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(SCIENCE)
TASKS = os.path.join(SCIENCE, "starter_tasks")
SHARED = os.path.join(TASKS, "_shared")
for p in (SHARED, os.path.join(SCIENCE, "recipes"), os.path.join(SCIENCE, "calibration"),
          os.path.join(SCIENCE, "anchors", "bbn-dpg-rate"), os.path.join(SCIENCE, "anchors", "desi-dr1-lrg-xi"),
          os.path.join(SCIENCE, "anchors", "planck-bandpowers"), os.path.join(TASKS, "bbn-omegab-dpg")):
    if p not in sys.path:
        sys.path.insert(0, p)
