#!/usr/bin/env python3
"""One-off diagnostic: is Workday limiting request volume, or blocking this network outright?
A few single requests, 20 seconds apart, plain headers. Prints status, total and a few titles."""
import json
import sys
import time

import httpx

TENANTS = [
    ("Target", "target.wd5.myworkdayjobs.com/target/targetcareers"),
    ("Salesforce", "salesforce.wd12.myworkdayjobs.com/salesforce/External_Career_Site"),
    ("Amgen", "amgen.wd1.myworkdayjobs.com/amgen/Careers"),
    ("Walmart", "walmart.wd5.myworkdayjobs.com/walmart/WalmartExternal"),
]
QUERIES = ["intern", "MBA intern", "MBA"]
SPACING = float(sys.argv[1]) if len(sys.argv) > 1 else 20

c = httpx.Client(timeout=30, headers={"User-Agent": "Mozilla/5.0 (compatible; job-radar/1.0; personal internship alerts)",
                                      "Accept": "application/json", "Content-Type": "application/json"})
first = True
for name, tok in TENANTS:
    host, tenant, site = tok.split("/")
    for q in QUERIES:
        if not first:
            time.sleep(SPACING)
        first = False
        t0 = time.time()
        try:
            r = c.post(f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
                       json={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": q})
            d = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            titles = [j.get("title") for j in d.get("jobPostings", [])[:4]]
            print(json.dumps({"company": name, "q": q, "status": r.status_code, "total": d.get("total"),
                              "retry_after": r.headers.get("retry-after"), "secs": round(time.time() - t0, 1),
                              "titles": titles}), flush=True)
        except Exception as e:
            print(json.dumps({"company": name, "q": q, "error": f"{type(e).__name__}: {e}"}), flush=True)
