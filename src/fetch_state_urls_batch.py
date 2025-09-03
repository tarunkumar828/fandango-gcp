# src/fetch_state_urls_batch.py
import os
import csv
import time
import re
import urllib.parse as up
from typing import List, Dict, Optional
import tempfile
import sys

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, StaleElementReferenceException
from selenium.webdriver.chrome.service import Service

# Use your existing GCS helpers
from src.common.gcs_io import download_blob_to_file, upload_file

BASE = "https://www.fandango.com"
STATES_INDEX = f"{BASE}/movietimes/movies-by-state"

MOVIE_TITLE_REGEX = re.compile(
    r"\bthey\s*call\s*him\s*o\.?\s*g\.?\b(?:\s*\(\d{4}\))?",
    re.IGNORECASE,
)
MOVIE_ID = "241979"

# --- Address parsing helpers ---
CITY_ST_ZIP_STRICT = re.compile(
    r'^(?P<city>.+?),\s*(?P<state>[A-Z]{2})\s+(?P<postal>\d{5}(?:-\d{4})?)$'
)
STATE_ZIP_FALLBACK = re.compile(
    r'(?P<state>[A-Z]{2})\s+(?P<postal>\d{5}(?:-\d{4})?)'
)

def _norm(s: Optional[str]) -> str:
    return (s or "").replace("\xa0", " ").strip()

def _inner_text(el) -> str:
    """Prefer innerText (preserves visual newlines); fall back to .text."""
    if el is None:
        return ""
    t = el.get_attribute("innerText") or el.text or ""
    return _norm(t)

def parse_address_block(raw_text: Optional[str]):
    """
    Returns: (street_full, city, state, postal)
    """
    t = _norm(raw_text)
    if not t:
        return None, None, None, None

    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    if not lines:
        return None, None, None, None

    if len(lines) >= 2:
        street = " ".join(lines[:-1])
        tail = lines[-1]
    else:
        street = lines[0]
        tail = lines[0]

    m = CITY_ST_ZIP_STRICT.search(tail)
    if m:
        return street, m.group("city"), m.group("state"), m.group("postal")

    m2 = STATE_ZIP_FALLBACK.search(tail)
    if m2:
        state = m2.group("state")
        postal = m2.group("postal")
        city = tail[:m2.start()].rstrip(" ,") or None
        return street, city, state, postal

    return street, None, None, None


def env(name: str, default: Optional[str] = None) -> str:
    v = os.environ.get(name, default)
    if v is None:
        print(f"[ERROR] Missing required env: {name}", file=sys.stderr)
        sys.exit(1)
    return v


def build_driver() -> webdriver.Chrome:
    print("[DEBUG] Building Chrome driver...")
    opts = webdriver.ChromeOptions()
    opts.add_argument("--headless=new")
    opts.add_argument("--window-size=1920,1080")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    opts.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
    # Chromium paths from Dockerfile ENV
    opts.binary_location = os.environ.get("CHROME_BIN", "/usr/bin/chromium")

    # Selenium 4 way to set pageLoadStrategy:
    opts.page_load_strategy = "eager"

    service = Service(os.environ.get("CHROMEDRIVER", "/usr/bin/chromedriver"))
    driver = webdriver.Chrome(service=service, options=opts)
    driver.set_page_load_timeout(60)
    driver.set_script_timeout(60)
    driver.implicitly_wait(0)

    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"}
        )
    except Exception:
        pass

    print("[DEBUG] Driver launched successfully")
    return driver


def smart_add_or_replace_query_param(url: str, key: str, value: str) -> str:
    parsed = up.urlparse(url)
    q = dict(up.parse_qsl(parsed.query, keep_blank_values=True))
    q[key] = value
    new_query = up.urlencode(q)
    return up.urlunparse(parsed._replace(query=new_query))


def force_lazy_load(driver, max_scrolls=6, pause=0.5):
    print(f"[DEBUG] Triggering lazy load scrolls (max={max_scrolls})...")
    last = 0
    for i in range(max_scrolls):
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(pause)
        new = driver.execute_script("return document.body.scrollHeight;")
        print(f"   [DEBUG] Scroll {i+1}/{max_scrolls}, height={new}")
        if new == last:
            break
        last = new
    driver.execute_script("window.scrollTo(0, 0);")
    time.sleep(0.2)


def try_download_states_csv(bucket: str, blob: str, local_path: str) -> bool:
    print(f"[DEBUG] Attempting to download states list from gs://{bucket}/{blob}")
    try:
        download_blob_to_file(bucket, blob, local_path)
        print(f"[DEBUG] Successfully downloaded states CSV to {local_path}")
        return True
    except Exception as e:
        print(f"[WARN] Could not download states list from GCS: {e}")
        return False


def scrape_state_links(driver, wait: WebDriverWait) -> List[Dict[str, str]]:
    print(f"[INFO] Visiting states index: {STATES_INDEX}")
    driver.get(STATES_INDEX)
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "ul.by-state__list")))
    links = driver.find_elements(By.CSS_SELECTOR, "ul.by-state__list a.by-state__link")
    print(f"[DEBUG] Found {len(links)} state links on index page")
    out = []
    for a in links:
        state = (a.text or "").strip()
        href = a.get_attribute("href")
        print(f"   [STATE LINK] {state} -> {href}")
        if state and href:
            out.append({"state": state, "href": href})
    out.sort(key=lambda x: x["state"].lower())
    return out


def parse_states_csv(path: str) -> List[Dict[str, str]]:
    print(f"[DEBUG] Parsing states from {path}")
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("state") and r.get("href"):
                print(f"   [CSV STATE] {r['state']} -> {r['href']}")
                rows.append({"state": r["state"], "href": r["href"]})
    rows.sort(key=lambda x: x["state"].lower())
    return rows


def yield_theaters_from_state(driver, wait: WebDriverWait, state_url: str) -> List[Dict[str, str]]:
    print(f"[INFO] Fetching theaters for state URL: {state_url}")
    driver.get(state_url)
    try:
        wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    except TimeoutException:
        print("[WARN] Timeout waiting for state page body")
        return []
    anchors = driver.find_elements(By.TAG_NAME, "a")
    print(f"[DEBUG] Found {len(anchors)} anchors on state page")
    theaters = []
    for a in anchors:
        href = a.get_attribute("href") or ""
        if href.endswith("/theater-page"):
            label = (a.text or "").strip()
            print(f"   [THEATER LINK] {label} -> {href}")
            theaters.append({"name_guess": label, "href": href})
    return theaters


def extract_theater_header(driver) -> Dict[str, Optional[str]]:
    print("[DEBUG] Extracting theater header...")
    data: Dict[str, Optional[str]] = {
        "theater_name": None, "address": None, "city": None, "state": None, "postal": None
    }

    candidates_name = [
        "h1.theater-header__name",
        "h1.thtr-header__name",
        "h1[data-qa='theater-name']",
        "h1",
    ]
    for sel in candidates_name:
        try:
            el = driver.find_element(By.CSS_SELECTOR, sel)
            txt = _inner_text(el)
            if txt:
                data["theater_name"] = txt
                break
        except NoSuchElementException:
            pass

    candidates_addr = [
        "[data-qa='theater-address']",
        ".theater-header__address",
        ".thtr-header__address",
        "address",
    ]
    addr_text = None
    for sel in candidates_addr:
        try:
            el = driver.find_element(By.CSS_SELECTOR, sel)
            txt = _inner_text(el)
            if txt:
                addr_text = txt
                break
        except NoSuchElementException:
            pass

    if addr_text:
        data["address"] = addr_text
        street, city, state, postal = parse_address_block(addr_text)
        data["city"] = city
        data["state"] = state
        data["postal"] = postal

    print(f"[DEBUG] Theater header parsed: {data}")
    return data


def find_target_movie_container(driver, wait: WebDriverWait):
    print("[DEBUG] Searching for target movie container...")
    try:
        cards = driver.find_elements(By.CSS_SELECTOR, "ul.thtr-mv-list li.thtr-mv-list__panel")
        print(f"[DEBUG] Found {len(cards)} movie cards")
        for c in cards:
            try:
                title_el = c.find_element(By.CSS_SELECTOR, ".thtr-mv-list__detail-title")
                title_txt = (title_el.text or "").strip()
                print(f"   [CARD TITLE] {title_txt}")
                if MOVIE_TITLE_REGEX.search(title_txt):
                    print("   [MATCH] Regex matched movie title")
                    return c
            except Exception:
                pass
    except Exception as e:
        print(f"[WARN] Error scanning cards: {e}")
    return None


def extract_movie_rows(driver, wait, state_label, theater_meta, target_date):
    print("[DEBUG] Extracting movie rows...")
    movie = find_target_movie_container(driver, wait)
    if movie is None:
        print("[INFO] Target movie not found in this theater")
        return []
    rows = []
    groups = movie.find_elements(By.CSS_SELECTOR, ".thtr-mv-list__amenity-group")
    if not groups:
        groups = [movie]
    for g in groups:
        format_name = "Standard"
        try:
            format_name = g.find_element(By.CSS_SELECTOR, "h3").text.strip()
        except Exception:
            pass
        items = g.find_elements(By.CSS_SELECTOR, "ol.showtimes-btn-list li")
        print(f"[DEBUG] Found {len(items)} showtime items for format {format_name}")
        for it in items:
            status, label, url = "unknown", "", ""
            try:
                a = it.find_element(By.CSS_SELECTOR, "a.showtime-btn--available")
                status = "available"
                label = a.text.strip()
                url = a.get_attribute("href") or ""
            except Exception:
                try:
                    s = it.find_element(By.CSS_SELECTOR, "span.showtime-btn--soldout")
                    status = "soldout"
                    label = s.text.strip()
                except Exception:
                    pass
            if label:
                print(f"   [SHOWTIME] {label} ({status}) {url}")
                rows.append([
                    state_label,
                    theater_meta.get("theater_name") or "",
                    theater_meta.get("address") or "",
                    format_name,
                    label,
                    status,
                    url,
                    driver.current_url,
                    target_date,
                ])
    return rows


def sanitize(name: str) -> str:
    return re.sub(r"[^a-z0-9\-]+", "-", name.lower()).strip("-")


def main():
    bucket = env("BUCKET")
    urls_prefix = os.environ.get("URLS_PREFIX", "urls_by_state")
    target_date = env("TARGET_DATE")
    job_index = int(env("JOB_INDEX"))
    states_blob = os.environ.get("STATES_BLOB", "")

    print(f"[INFO] BUCKET={bucket}")
    print(f"[INFO] URLS_PREFIX={urls_prefix}")
    print(f"[INFO] TARGET_DATE={target_date}")
    print(f"[INFO] JOB_INDEX={job_index}")
    if states_blob:
        print(f"[INFO] STATES_BLOB={states_blob}")

    driver = build_driver()
    wait = WebDriverWait(driver, 20)

    try:
        states = []
        if states_blob:
            with tempfile.TemporaryDirectory() as td:
                local_states = os.path.join(td, "states.csv")
                if try_download_states_csv(bucket, states_blob, local_states):
                    states = parse_states_csv(local_states)
        if not states:
            states = scrape_state_links(driver, wait)
        total_states = len(states)
        print(f"[INFO] Total states discovered: {total_states}")

        if job_index >= total_states:
            print(f"[INFO] JOB_INDEX {job_index} >= {total_states}; exiting")
            return

        state_label = states[job_index]["state"]
        state_url = states[job_index]["href"]
        print(f"[INFO] Selected state: {state_label} ({state_url})")

        theaters = yield_theaters_from_state(driver, wait, state_url)
        print(f"[INFO] Found {len(theaters)} theaters in {state_label}")

        header = ["State","Theater Name","Address","Format","Showtime","Status",
                  "Show URL","Theater URL","Date"]

        with tempfile.TemporaryDirectory() as td:
            local_csv = os.path.join(td, f"{sanitize(state_label)}.csv")
            with open(local_csv, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(header)
                for t in theaters:
                    base_theater_url = t["href"]
                    dated_url = smart_add_or_replace_query_param(base_theater_url, "date", target_date)
                    print(f"[DEBUG] Visiting theater {t['name_guess']} URL={dated_url}")
                    try:
                        driver.get(dated_url)
                        wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
                    except Exception as e:
                        print(f"[WARN] Error loading theater page: {e}")
                        continue
                    header_meta = extract_theater_header(driver)
                    rows = extract_movie_rows(driver, wait, state_label, header_meta, target_date)
                    for r in rows:
                        writer.writerow(r)
                    time.sleep(0.2)

            dest_blob = f"{urls_prefix}/{target_date}/{job_index:02d}-{sanitize(state_label)}.csv"
            print(f"[DEBUG] Uploading results to gs://{bucket}/{dest_blob}")
            upload_file(bucket, dest_blob, local_csv)
            print(f"✅ Uploaded gs://{bucket}/{dest_blob}")

    finally:
        try:
            driver.quit()
            print("[DEBUG] Driver closed")
        except Exception:
            pass


if __name__ == "__main__":
    main()
