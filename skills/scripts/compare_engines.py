#!/usr/bin/env python3
import argparse
import json
from _api import api_get, safe_segment

parser = argparse.ArgumentParser()
parser.add_argument("exp_id")
parser.add_argument("--partition", default=None)
args = parser.parse_args()
eid = safe_segment(args.exp_id, "exp_id")
params = {"partition": args.partition} if args.partition else {}
print(json.dumps(api_get(f"/v1/results/{eid}/compare", params=params), indent=2))
