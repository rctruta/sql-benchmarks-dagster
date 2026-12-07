#!/usr/bin/env python3
import json
import sys
from _api import api_get, safe_segment

if len(sys.argv) < 2:
    print("Usage: get_template.py <name>")
    sys.exit(1)
name = safe_segment(sys.argv[1], "template name")
print(json.dumps(api_get(f"/v1/catalog/templates/{name}"), indent=2))
