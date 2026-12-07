#!/usr/bin/env python3
import json
import sys
from _api import api_get, safe_segment

if len(sys.argv) < 2:
    print("Usage: get_replication_stability.py <exp_id>")
    sys.exit(1)
eid = safe_segment(sys.argv[1], "exp_id")
print(json.dumps(api_get(f"/v1/results/{eid}/projections/stability"), indent=2))
