import json, os, sys, time, hashlib, urllib.request, urllib.parse, urllib.error, uuid

TOKEN = sys.argv[1]
SRC = sys.argv[2]
KEY = sys.argv[3]          # e.g. free/TLBrowser-v1.1.12.exe
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
API = "https://api.cloudflare.com/client/v4"
ZID = "2d02a890563800f1712c1c599146e60b"
BUCKET = "tlstudio-dl"
SECRET = uuid.uuid4().hex[:24]
SNAME = "r2up-tmp"


def call(method, path, body=None, ctype="application/json", raw=None):
    url = API + path
    data = None
    if raw is not None:
        data = raw
    elif body is not None:
        data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + TOKEN)
    req.add_header("User-Agent", UA)
    if data is not None:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        txt = e.read().decode(errors="replace")[:800]
        return {"success": False, "status": e.code, "errors": [{"message": txt}]}


print("[1] verify token")
r = call("GET", "/user/tokens/verify")
print("   ", r.get("success"), r.get("result", {}).get("status"))

print("[2] accounts")
r = call("GET", "/accounts")
acc = (r.get("result") or [{}])[0].get("id")
print("   account =", acc)

print("[3] deploy temp worker")
script = """
export default {
  async fetch(req, env) {
    const u = new URL(req.url);
    if (u.searchParams.get('k') !== '%s') return new Response('no', { status: 403 });
    const key = u.searchParams.get('name');
    if (!key) return new Response('noname', { status: 400 });
    const obj = await env.DOWNLOADS.put(key, req.body, { httpMetadata: { contentType: 'application/octet-stream' } });
    return Response.json({ ok: true, key: key, size: obj.size });
  }
};
""" % SECRET

meta = {
    "main_module": "worker.mjs",
    "compatibility_date": "2024-01-01",
    "bindings": [{"type": "r2_bucket", "name": "DOWNLOADS", "bucket_name": BUCKET}],
}

boundary = "----r2up" + uuid.uuid4().hex
parts = []
parts.append(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"metadata\"\r\nContent-Type: application/json\r\n\r\n" + json.dumps(meta) + "\r\n").encode())
parts.append(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"worker.mjs\"; filename=\"worker.mjs\"\r\nContent-Type: application/javascript+module\r\n\r\n").encode())
parts.append(script.encode())
parts.append(("\r\n--" + boundary + "--\r\n").encode())
body = b"".join(parts)
r = call("PUT", "/accounts/%s/workers/scripts/%s" % (acc, SNAME), raw=body,
         ctype="multipart/form-data; boundary=" + boundary)
print("   ", r.get("success"), str(r.get("errors"))[:300])

print("[4] create route")
r = call("POST", "/zones/%s/workers/routes" % ZID, {"pattern": "api.tlstudio.cn/__r2up*", "script": SNAME})
route_id = (r.get("result") or {}).get("id")
print("   ", r.get("success"), "route=", route_id, str(r.get("errors"))[:200])
if not r.get("success"):
    sys.exit(2)

try:
    print("[5] upload", KEY)
    size = os.path.getsize(SRC)
    with open(SRC, "rb") as f:
        data = f.read()
    url = "https://api.tlstudio.cn/__r2up?k=%s&name=%s" % (SECRET, urllib.parse.quote(KEY))
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("User-Agent", UA)
    req.add_header("Content-Type", "application/octet-stream")
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=600) as resp:
        print("   ", resp.read().decode()[:300], "%.1fs" % (time.time() - t0))

    print("[6] verify download")
    dl = "https://api.tlstudio.cn/dl/" + KEY + "?cb=" + uuid.uuid4().hex[:6]
    req = urllib.request.Request(dl)
    req.add_header("User-Agent", UA)
    with urllib.request.urlopen(req, timeout=600) as resp:
        remote = resp.read()
    h1 = hashlib.sha256(data).hexdigest()
    h2 = hashlib.sha256(remote).hexdigest()
    print("    local ", len(data), h1)
    print("    remote", len(remote), h2)
    print("    MATCH" if h1 == h2 and len(data) == size else "    MISMATCH")
finally:
    print("[7] cleanup")
    if route_id:
        r = call("DELETE", "/zones/%s/workers/routes/%s" % (ZID, route_id))
        print("    route deleted", r.get("success"))
    r = call("DELETE", "/accounts/%s/workers/scripts/%s" % (acc, SNAME))
    print("    worker deleted", r.get("success"))
