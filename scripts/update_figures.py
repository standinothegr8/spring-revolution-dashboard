#!/usr/bin/env python3
"""Refresh the dashboard's headline figures from AAPP and UNHCR.

Run daily by .github/workflows/update-figures.yml. It edits only the
<script id="live-figures"> JSON block in assets/dashboard.html (and mirrors
the file to public/index.html). If a source can't be read, or a value fails
a sanity check, that figure is left unchanged. The script exits with an error
when AAPP data is more than five days old, so GitHub emails the owner.
"""
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, "assets", "dashboard.html")
MIRROR = os.path.join(ROOT, "public", "index.html")
UA = "SpringRevolutionDashboard/1.0 (+https://spring-revolution-dashboard.vercel.app; daily figures refresh)"
BLOCK = re.compile(r'(<script id="live-figures" type="application/json">)(.*?)(</script>)', re.S)

UNHCR_REFUGEES = "https://data.unhcr.org/population/?widget_id=705423&sv_id=59&population_group=5512"
UNHCR_IDP = "https://data.unhcr.org/population/?widget_id=705432&sv_id=59&population_group=4999"


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def text_of(page_html):
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page_html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t))


def num(s):
    return int(s.replace(",", ""))


def parse_aapp(text):
    k = re.search(r"total of \(([\d,]+)\) people[^.]{0,120}?have been killed", text)
    a = re.search(r"total of \(([\d,]+)\) people have been arrested", text, re.I)
    d = re.search(r"\(([\d,]+)\) are confirmed to still be in detention, while \(([\d,]+)\) remain to be verified", text)
    if not (k and a and d):
        return None
    return {"killed": num(k.group(1)), "arrested": num(a.group(1)),
            "detained_confirmed": num(d.group(1)), "detained_pending": num(d.group(2))}


def fetch_aapp(today):
    """Newest daily briefing within the last 10 days: (date, url, figures)."""
    for back in range(0, 11):
        day = today - dt.timedelta(days=back)
        for yr in (f"{day:%y}", f"{day:%Y}"):
            url = f"https://aappb.org/daily-{day.day}-{day.month}-{yr}/"
            try:
                figs = parse_aapp(text_of(get(url)))
            except Exception:
                continue
            if figs:
                return day, url, figs
    return None


def fetch_unhcr(url):
    data = json.loads(get(url)).get("data") or []
    rows = [r for r in data if r.get("individuals") and r.get("date")]
    if not rows:
        return None
    row = max(rows, key=lambda r: r["date"])
    return row["date"][:10], int(float(row["individuals"]))


def plausible(old, new, lo=0.98, hi=1.15):
    return old is None or (old * lo <= new <= old * hi + 50)


def main():
    page = open(PAGE, encoding="utf-8").read()
    m = BLOCK.search(page)
    if not m:
        sys.exit("live-figures block not found in assets/dashboard.html")
    figs = json.loads(m.group(2))
    before = dict(figs)
    notes = []
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=6, minutes=30))).date()  # Myanmar time

    aapp = fetch_aapp(today)
    if aapp:
        day, url, new = aapp
        if day.isoformat() > figs.get("aapp_date", ""):
            ok = (plausible(figs.get("killed"), new["killed"]) and plausible(figs.get("arrested"), new["arrested"])
                  and 5000 <= new["detained_confirmed"] <= new["arrested"])
            if ok:
                figs.update(new, aapp_date=day.isoformat(), aapp_url=url, asof=day.isoformat())
                notes.append(f"AAPP {day}: killed {new['killed']:,}, arrested {new['arrested']:,}, detained {new['detained_confirmed']:,} + {new['detained_pending']:,}")
            else:
                notes.append(f"AAPP {day}: values failed sanity check, kept previous ({new})")
        else:
            notes.append(f"AAPP: no briefing newer than {figs.get('aapp_date')}")
    else:
        notes.append("AAPP: could not read any briefing from the last 10 days")

    for key, date_key, url, label in (("refugees", "refugees_date", UNHCR_REFUGEES, "UNHCR refugees"),
                                      ("idp", "idp_date", UNHCR_IDP, "UNHCR IDPs")):
        try:
            res = fetch_unhcr(url)
        except Exception as e:
            res = None
            notes.append(f"{label}: request failed ({e.__class__.__name__})")
        if res:
            d, v = res
            if d > figs.get(date_key, "") and plausible(figs.get(key), v, 0.7, 1.4):
                figs[key], figs[date_key] = v, d
                notes.append(f"{label} {d}: {v:,}")
            elif d <= figs.get(date_key, ""):
                notes.append(f"{label}: no data newer than {figs.get(date_key)}")
            else:
                notes.append(f"{label} {d}: {v:,} failed sanity check, kept previous")

    changed = figs != before
    if changed:
        page = page[:m.start(2)] + json.dumps(figs) + page[m.end(2):]
        for path in (PAGE, MIRROR):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(page)

    report = ("Updated figures" if changed else "No change") + "\n" + "\n".join("- " + n for n in notes)
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(report + "\n")

    age = (today - dt.date.fromisoformat(figs["aapp_date"])).days
    if age > 5:
        sys.exit(f"AAPP figures are {age} days old; the briefing page format may have changed.")


if __name__ == "__main__":
    main()
