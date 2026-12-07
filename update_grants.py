#!/usr/bin/env python3
"""Download statens-tilskudspuljer.dk XML export, clean it, diff against the
previous run and write grants_all.csv + grants_changes.csv."""
import csv, hashlib, html, os, re, sys, urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime

URL = "https://www.statens-tilskudspuljer.dk/DataExport/statens-tilskudspuljer.xml"
ALL_FILE = "grants_all.csv"
CHANGES_FILE = "grants_changes.csv"
SOURCE_FILE = os.environ.get("SOURCE_FILE")  # optional local XML, for testing

FIELDS = ["AuthorityName", "Title", "IsActive", "IsEUFunded", "IsApplicantModule",
          "Created", "Modified", "NextDeadline", "AllDeadlines", "Keywords",
          "ApplicantGroup", "Purpose", "Economy", "TimeHorizon", "Assessment",
          "PoolViewLink", "AuthorityPoolApplicationLink"]
TEXT_FIELDS = {"ApplicantGroup", "Purpose", "Economy", "TimeHorizon", "Assessment"}


def fetch():
    if SOURCE_FILE:
        return open(SOURCE_FILE, "rb").read()
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0 grants-tracker"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    print(f"Downloaded {len(data):,} bytes, HTTP {r.status}, type {r.headers.get('Content-Type')}")
    return data


def clean_text(s):
    if not s:
        return ""
    s = s.replace("<![CDATA[", "").replace("]]>", "")
    s = html.unescape(s)                      # entity-escaped HTML -> real tags
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</div>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)            # strip tags
    s = html.unescape(s).replace("\xa0", " ")  # &#160; etc.
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\s*\n\s*", "\n", s)
    return s.strip()


def iso_date(s):
    s = (s or "").strip()
    for fmt in ("%d-%m-%Y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return s


def parse(data):
    if b"<Pools" not in data[:2000]:
        sys.exit("ERROR: response is not the expected XML (login page or block?). First 300 bytes:\n"
                 + data[:300].decode("utf-8", "replace"))
    root = ET.fromstring(data)
    rows, seen = [], {}
    for pool in root.iter("Pool"):
        row = {}
        for f in FIELDS:
            el = pool.find(f)
            if f == "Keywords":
                kws = [clean_text(k.text) for k in (el.iter("Keyword") if el is not None else [])]
                row[f] = "; ".join(k for k in kws if k)
            else:
                v = el.text if el is not None and el.text else ""
                row[f] = clean_text(v) if f in TEXT_FIELDS else v.strip()
        for f in ("Created", "Modified", "NextDeadline"):
            row[f] = iso_date(row[f])
        base = f"{row['AuthorityName']}|{row['Title']}|{row['Created']}"
        seen[base] = seen.get(base, 0) + 1
        row["Key"] = base if seen[base] == 1 else f"{base}|{seen[base]}"
        row["Hash"] = hashlib.sha256("\x1f".join(row[f] for f in FIELDS).encode()).hexdigest()[:16]
        rows.append(row)
    return rows


def read_csv(path):
    if not os.path.exists(path):
        return None
    with open(path, newline="", encoding="utf-8-sig") as f:
        return {r["Key"]: r for r in csv.DictReader(f)}


def main():
    rows = parse(fetch())
    print(f"Parsed {len(rows)} pools")
    if len(rows) < 100:
        sys.exit("ERROR: suspiciously few pools, aborting without overwriting data")
    old = read_csv(ALL_FILE)
    today = date.today().isoformat()
    cols = ["Key", "Hash"] + FIELDS
    new_map = {r["Key"]: r for r in rows}
    changes = []
    if old is not None:  # first run is a baseline: no change log
        for k, r in new_map.items():
            o = old.get(k)
            if o is None:
                changes.append((today, "new", r, ""))
            elif o["Hash"] != r["Hash"]:
                diff = [f for f in FIELDS if o.get(f, "") != r[f]]
                kind = "deactivated" if o["IsActive"] == "True" and r["IsActive"] != "True" else "changed"
                changes.append((today, kind, r, ", ".join(diff)))
        for k, o in old.items():
            if k not in new_map:
                changes.append((today, "removed", o, ""))
    with open(ALL_FILE, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r["AuthorityName"], r["Title"])))
    if changes:
        exists = os.path.exists(CHANGES_FILE)
        with open(CHANGES_FILE, "a", newline="", encoding="utf-8-sig" if not exists else "utf-8") as f:
            w = csv.writer(f)
            if not exists:
                w.writerow(["RunDate", "Change", "AuthorityName", "Title", "IsActive",
                            "NextDeadline", "PoolViewLink", "ChangedFields"])
            for d, kind, r, diff in changes:
                w.writerow([d, kind, r["AuthorityName"], r["Title"], r["IsActive"],
                            r["NextDeadline"], r["PoolViewLink"], diff])
    print(f"{'Baseline run' if old is None else len(changes)} change(s) logged")


if __name__ == "__main__":
    main()
