#!/usr/bin/env python3
import argparse
import json
from _api import api_get

parser = argparse.ArgumentParser()
parser.add_argument("--category", required=True)
args = parser.parse_args()
print(json.dumps(api_get("/v1/catalog/suites", params={"category": args.category}), indent=2))
