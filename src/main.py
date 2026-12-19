"""tegux: cache stats.

Reads recorded HTTP exchanges (request, blank line, response; blocks split by
a line of ``===``), judges how each response can be cached and prints totals.

>>> REQ = "GET /a HTTP/1.1\\nHost: x\\n\\n"
>>> check(REQ + "HTTP/1.1 200 OK\\nCache-Control: max-age=60")[:3]
('ok', 'fresh', 'fresh for 60s')
>>> check(REQ + "HTTP/1.1 200 OK\\nETag: \\"1\\"")[2]
'revalidates with a validator'
>>> check(REQ + "HTTP/1.1 200 OK\\nCache-Control: no-store")[2]
'uncacheable (no-store)'
>>> check(REQ + "HTTP/1.1 200 OK")[0]
'warn'
>>> check("POST /a HTTP/1.1\\n\\nHTTP/1.1 302 Found\\nLocation: /b")[0]
'warn'
>>> run([])
2
"""
import json
import re
import sys

VERSION = "0.3.7"


def parse(block):
    """Split one exchange into (request_line, req_headers, status, resp_headers, body)."""
    lines = block.strip("\n").split("\n")
    sep = next((i for i, l in enumerate(lines) if l.startswith("HTTP/")), None)
    req, resp = (lines, []) if sep is None else (lines[:sep], lines[sep:])

    def heads(ls):
        d = {}
        for l in ls[1:]:
            if not l.strip():
                break
            k, _, v = l.partition(":")
            d[k.strip().lower()] = v.strip()
        return d

    body = ""
    if resp and "" in resp:
        body = "\n".join(resp[resp.index("") + 1:]).strip()
    return (req[0].strip() if req else "", heads(req), resp[0].strip() if resp else "", heads(resp), body)


def bucket_of(code, h, cc):
    """Return (bucket, note) describing how the response can be cached."""
    if code == 304:
        return "revalidated", "revalidated, served from cache"
    if "no-store" in cc:
        return "uncacheable", "uncacheable (no-store)"
    age = re.search(r"s-maxage=(\d+)|max-age=(\d+)", cc)
    if age and "no-cache" not in cc:
        return "fresh", "fresh for %ss" % (age.group(1) or age.group(2))
    if "etag" in h or "last-modified" in h:
        return "revalidate", "revalidates with a validator"
    return "none", "no Cache-Control and no validator, so caches must guess"


def check(block):
    """Return (status, bucket, note, fixed_block) for one exchange."""
    rline, rh, sline, h, body = parse(block)
    m = re.match(r"HTTP/\S+\s+(\d{3})", sline)
    if not m:
        return "warn", "none", "no response status line found", block
    code = int(m.group(1))
    method = rline.split(" ")[0].upper() if rline else "GET"
    bucket, note = bucket_of(code, h, h.get("cache-control", "").lower())
    ao = h.get("access-control-allow-origin")
    if code == 304 and body:
        return "warn", bucket, "a 304 response carries no body, so validators matter", block
    if code in (301, 302) and method in ("POST", "PUT", "PATCH", "DELETE"):
        return "warn", bucket, "%d turns %s into GET on many clients; 307 and 308 keep the method" % (code, method), block
    if ao == "*" and h.get("access-control-allow-credentials", "").lower() == "true":
        return "warn", bucket, "Access-Control-Allow-Origin cannot be '*' when credentials are included", block
    if ao and ao != "*" and "origin" not in h.get("vary", "").lower():
        return "fix", bucket, "Vary: Origin is needed when the allowed origin depends on the request", block.rstrip("\n") + "\nVary: Origin"
    return ("warn" if bucket == "none" else "ok"), bucket, note, block


def run(argv):
    """Check the inputs named in argv and return an exit code."""
    quiet = fix = stdin = strict = as_json = False
    files, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--quiet":
            quiet = True
        elif a == "--fix":
            fix = True
        elif a == "--strict":
            strict = True
        elif a in ("--stdin", "-"):
            stdin = True
        elif a == "--report":
            if i + 1 < len(argv) and argv[i + 1] == "json":
                as_json = True
                i += 1
        elif a.startswith("--"):
            print("tegux: unknown flag " + a, file=sys.stderr)
            return 2
        else:
            files.append(a)
        i += 1
    if not files and not stdin:
        print("usage: tegux FILE", file=sys.stderr)
        return 2
    try:
        text = sys.stdin.read() if stdin else open(files[0], encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        print("tegux: cannot read " + ("stdin" if stdin else files[0]), file=sys.stderr)
        return 2
    blocks = [b for b in re.split(r"(?m)^===\s*$", text.replace("\r\n", "\n")) if b.strip()]
    code, out = 0, []
    totals = {"fresh": 0, "revalidate": 0, "revalidated": 0, "uncacheable": 0, "none": 0}
    for n, block in enumerate(blocks, 1):
        status, bucket, note, fixed = check(block)
        out.append(fixed.strip("\n"))
        totals[bucket] += 1
        if not quiet:
            print(json.dumps({"request": n, "status": status, "note": note}) if as_json
                  else "tegux: request %d: %s - %s" % (n, status, note))
        if status != "ok":
            code = 1
            if strict:
                break
    if not quiet and blocks:
        summ = "%d fresh, %d revalidate, %d revalidated, %d uncacheable, %d unknown" % (
            totals["fresh"], totals["revalidate"], totals["revalidated"], totals["uncacheable"], totals["none"])
        print(json.dumps({"summary": totals}) if as_json else "tegux: summary: " + summ)
    if fix:
        data = "\n===\n".join(out) + "\n"
        if stdin:
            sys.stdout.write(data)
        else:
            with open(files[0] + ".fixed", "w", encoding="utf-8") as f:
                f.write(data)
    return code


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
