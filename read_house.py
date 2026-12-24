"""Reads the stock trade reports ("periodic transaction reports") that members of the US House file.

Source: https://disclosures-clerk.house.gov/FinancialDisclosure (official, public).
Writes data/house-YEAR.json: every report on the official list, with its trades.
A report that is a scanned picture, or that did not read cleanly, keeps its link and says so in "status":
nothing is dropped silently.
"""
import argparse, datetime, io, json, pathlib, re, sys, time, urllib.error, urllib.request, zipfile
import xml.etree.ElementTree as ET
import pdfplumber

SITE = "https://disclosures-clerk.house.gov/public_disc"
AGENT = "congress-trades reader (non-commercial)"
READER = 1  # raise this to read every report again after changing how reports are read
DATE = re.compile(r"^\d\d/\d\d/\d{4}$")
KIND = re.compile(r"\[([A-Z0-9]{2})\]")
TICKER = re.compile(r"\(([A-Z][A-Z0-9]{0,5}(?:[./$-][A-Z]{1,3})?)\)")


def fetch(url, tries=3):
    for attempt in range(tries):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": AGENT})
            with urllib.request.urlopen(request, timeout=60) as answer:
                return answer.read()
        except urllib.error.HTTPError as error:
            if error.code in (403, 404, 429):  # refused or missing: do not press on
                raise
            if attempt == tries - 1:
                raise
        except OSError:
            if attempt == tries - 1:
                raise
        time.sleep(5 * (attempt + 1))


def iso(day):
    return datetime.datetime.strptime(day, "%m/%d/%Y").date().isoformat()


def report_list(year):
    with zipfile.ZipFile(io.BytesIO(fetch(f"{SITE}/financial-pdfs/{year}FD.zip"))) as box:
        root = ET.fromstring(box.read(f"{year}FD.xml").decode("utf-8-sig"))
    reports = []
    for item in root.iter("Member"):
        field = lambda name: (item.findtext(name) or "").strip()
        if field("FilingType") == "P":
            reports.append({"id": field("DocID"), "name": " ".join(f"{field('First')} {field('Last')} {field('Suffix')}".split()),
                            "seat": field("StateDst"), "filed": iso(field("FilingDate")),
                            "link": f"{SITE}/ptr-pdfs/{year}/{field('DocID')}.pdf"})
    return reports


def lines_of(page):
    """The page's words, grouped into lines from top to bottom."""
    lines = []
    for word in sorted(page.extract_words(x_tolerance=1.5, y_tolerance=2), key=lambda w: (w["top"], w["x0"])):
        if lines and abs(lines[-1][0]["top"] - word["top"]) < 3:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [sorted(line, key=lambda w: w["x0"]) for line in lines]


def label_of(line):
    """The small grey labels under a trade ("Description:" and so on) come out as a first letter and unreadable marks."""
    if "\x00" not in line[0]["text"] or not 95 < line[0]["x0"] < 125:
        return None
    end = next((i for i, word in enumerate(line[:4]) if word["text"].endswith(":")), None)
    return None if end is None else (line[0]["text"][0], " ".join(word["text"] for word in line[end + 1:]))


def read_pdf(data):
    """(trades, problem). A trade starts on the line that holds its type and date; its asset and amount can run on below, or on the next page."""
    trades, text, now, part = [], "", None, None
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            table = page.page_number > 1  # page 1 starts with the member's details
            for line in lines_of(page):
                words = [word["text"] for word in line]
                joined = " ".join(words)
                text += joined + "\n"
                if words[:2] == ["ID", "Owner"]:
                    table = True
                    continue
                if words[0] == "*" and "complete list" in joined:
                    now = None
                    break
                if not table or words[0] in ("Type", "$200?") and line[0]["x0"] > 250:
                    continue
                column = lambda low, high: [w["text"] for w in line if low <= w["x0"] < high]
                kind, dates = " ".join(column(258, 322)), [w for w in column(322, 442) if DATE.match(w)]
                if kind[:1] in ("P", "S", "E") and dates:
                    now = {"owner": " ".join(column(60, 100)), "asset": column(100, 258), "type": kind, "date": iso(dates[0]), "amount": column(442, 522), "note": "", "account": "", "state": ""}
                    trades.append(now)
                    part = "asset"
                    continue
                if now is None:
                    continue
                label = label_of(line)
                if label:
                    part = {"D": "note", "C": "note", "S": "account", "F": "state"}.get(label[0], "other")
                    if part != "other":
                        now[part] = " ".join(filter(None, [now[part], label[1]]))
                elif part == "asset":
                    now["asset"] += column(100, 258)
                    now["amount"] += column(442, 522)
                    now["type"] = " ".join([now["type"], *column(258, 322)])
                elif part == "note":
                    now[part] += " " + joined
    if not text.strip():
        return [], "scan"
    clean = [tidy(trade) for trade in trades]
    written = len(re.findall(r"\d\d/\d\d/\d{4} \d\d/\d\d/\d{4}", text))
    if not clean or len(clean) != written or any(trade["low"] is None or not trade["asset"] for trade in clean):
        return clean, "check"
    return clean, ""


def tidy(trade):
    asset = " ".join(trade["asset"])
    kind = KIND.findall(asset)
    asset = " ".join(KIND.sub("", asset).split())
    ticker = TICKER.findall(asset)
    amount = " ".join(trade["amount"])
    money = [int(figure.replace(",", "")) for figure in re.findall(r"\$([\d,]+)", amount)]
    low = money[0] if money else None
    # "Over $1,000,000" has no upper end; a single plain figure is the exact amount
    high = money[1] if len(money) > 1 else None if "over" in amount.lower() else low
    row = {"owner": trade["owner"], "asset": asset, "ticker": ticker[-1] if ticker else "", "kind": kind[-1] if kind else "",
           "type": " ".join(trade["type"].split()), "date": trade["date"], "low": low, "high": high}
    note = " ".join(trade["note"].replace("\x00", "").split())[:300]
    if note:
        row["note"] = note
    if trade["state"].strip() not in ("", "New"):
        row["state"] = trade["state"].strip()
    return row


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def update(year, folder, limit):
    """Reads the reports that are new since last time. Returns how many."""
    path = folder / f"house-{year}.json"
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"reports": []}
    known = {report["id"]: report for report in old["reports"]} if old.get("reader") == READER else {}
    listed = report_list(year)
    if len(listed) < len(old["reports"]) * 0.95:
        raise SystemExit(f"{year}: the official list shrank from {len(old['reports'])} to {len(listed)}. Keeping the old file.")
    now, reports, fresh = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), [], 0
    for report in listed:
        before = known.get(report["id"])
        if before and before["status"] != "later":
            reports.append({**before, **report})
            continue
        if fresh >= limit:
            reports.append({**report, "status": "later", "trades": []})
            continue
        fresh += 1
        try:
            data = fetch(report["link"])
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            trades, status = [], "later"  # listed before its file is up: try again next time
        else:
            try:
                trades, status = read_pdf(data)
            except Exception as error:  # one odd file must not stop the rest
                print(report["id"], repr(error), file=sys.stderr)
                trades, status = [], "check"
        reports.append({**report, "status": status, **({"seen": now} if known else {}), "trades": trades})
        time.sleep(0.5)
    reports.sort(key=lambda report: (report["filed"], report["id"]), reverse=True)
    if reports != old["reports"] or old.get("reader") != READER:
        save(path, {"source": "https://disclosures-clerk.house.gov/FinancialDisclosure", "reader": READER, "reports": reports})
    print(f"{year}: {len(reports)} reports, {fresh} new, {sum(r['status'] == 'scan' for r in reports)} scanned, "
          f"{sum(r['status'] == 'check' for r in reports)} to check, {sum(len(r['trades']) for r in reports)} trades")
    return fresh


def main():
    options = argparse.ArgumentParser()
    options.add_argument("--folder", type=pathlib.Path, default=pathlib.Path("data"))
    options.add_argument("--limit", type=int, default=1500, help="most reports to read in one go")
    options = options.parse_args()
    options.folder.mkdir(exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    for year in (now.year - 1, now.year):
        try:
            update(year, options.folder, options.limit)
        except urllib.error.HTTPError as error:
            if not (error.code == 404 and year == now.year and now.month == 1):  # the new year's list starts some days into January
                raise
    # The terminal warns when this stamp gets old. Saved every 6 hours, so quiet days do not add 24 changes.
    stamp = options.folder / "checked.json"
    last = json.loads(stamp.read_text())["checked"] if stamp.exists() else ""
    if last < (now - datetime.timedelta(hours=6)).strftime("%Y-%m-%dT%H:%MZ"):
        save(stamp, {"checked": now.strftime("%Y-%m-%dT%H:%MZ")})


if __name__ == "__main__":
    main()
