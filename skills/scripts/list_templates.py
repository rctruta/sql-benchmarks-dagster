#!/usr/bin/env python3
import json
from _api import api_get

print(json.dumps(api_get("/v1/catalog/templates"), indent=2))
