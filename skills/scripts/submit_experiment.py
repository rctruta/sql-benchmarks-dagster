#!/usr/bin/env python3
import argparse
import json
from _api import api_post

parser = argparse.ArgumentParser()
parser.add_argument("--yaml-file", required=True)
args = parser.parse_args()
with open(args.yaml_file, "r", encoding="utf-8") as f:
    yaml_content = f.read()
print(json.dumps(api_post("/v1/experiments", {"config_yaml": yaml_content}, timeout=30), indent=2))
