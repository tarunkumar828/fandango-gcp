# src/process_seat_count_batch.py
import os, time, tempfile, json, random, sys
import pandas as pd
from typing import Tuple, List, Optional, Callable, Dict
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.chrome.service import Service

# ---- GCS helpers -------------------------------------------------------------
# We prefer your existing helpers; if list/exists aren't available, we fall back
# to google-cloud-storage (already a transitive dep for many setups).
from src.common.gcs_io import download_blob_to_file, upload_file
try:
    from src.common.gcs_io import list_blobs, blob_exists   # optional in your repo
except Exception:
    list_blobs = None
    blob_exists = None

# ---- Tunables ---------------------------------------------------------------
EXPLICIT_WAIT_SEC = 20
PAGE_LOAD_TIMEOUT = 45
SCRIPT_TIMEOUT    = 30
RETRIES_PER_URL   = 3
JSON_WAIT_SEC     = 20
JSON_URL_HINTS    = ["/seats", "/Seat", "/seatmap"]   # adjust if needed
DOM_READY_SEL     = "#SeatMapLayout"                  # presence only
RECYCLE_EVERY_N   = 40
RETRY_LOCALHOST   = 1
JITTERS_SEC       = [(0.0, 0.0), (0.6, 1.2), (1.0, 2.0)]  # jitter per attempt

# =========================
# WebDriver (headless + perf logs)
# =========================
def build_driver() -> webdriver.Chrome:
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service

    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    options.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
    options.binary_location = os.environ.get("CHROME_BIN", "/usr/bin/chromium")

    # ✅ Selenium 4 / W3C-compliant performance logs
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    # Do NOT set "loggingPrefs" (legacy) — it triggers InvalidArgumentException.

    service = Service(os.environ.get("CHROMEDRIVER", "/usr/bin/chromedriver"))

    driver = webdriver.Chrome(service=service, options=options)
    driver.set_page_load_timeout(PAGE_LOAD_TIMEOUT)
    driver.set_script_timeout(SCRIPT_TIMEOUT)
    driver.implicitly_wait(0)

    try:
        # Enable the DevTools Network domain so Network.getResponseBody works
        driver.execute_cdp_cmd("Network.enable", {})
        # Reduce naive bot heuristics
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"}
        )
    except Exception:
        pass

    return driver



# =========================
# Resilience helpers
# =========================
def _is_local_driver_hang(exc: Exception) -> bool:
    msg = (str(exc) or "").lower()
    return ("httpconnectionpool" in msg and "localhost" in msg) or ("maxretryerror" in msg and "localhost" in msg)

def navigate_with_recovery(driver: webdriver.Chrome, url: str, wait: WebDriverWait,
                           build_driver_func: Callable[[], webdriver.Chrome],
                           retries: int = RETRY_LOCALHOST) -> webdriver.Chrome:
    attempt = 0
    while True:
        attempt += 1
        print(f"[DEBUG] GET {url} (attempt {attempt})")
        try:
            driver.switch_to.default_content()
        except Exception:
            pass
        try:
            driver.get(url)
            wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            return driver
        except TimeoutException as te:
            print(f"[WARN] Page load timeout: {te} -> window.stop()")
            try:
                driver.execute_script("window.stop();")
                wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
                return driver
            except Exception as inner:
                print(f"[WARN] window.stop() failed: {inner}")
                if attempt > retries:
                    return driver
        except WebDriverException as we:
            print(f"[WARN] WebDriverException: {we}")
            if _is_local_driver_hang(we) and attempt <= retries:
                try: driver.quit()
                except Exception: pass
                print("[DEBUG] Rebuilding driver after localhost hang...")
                driver = build_driver_func()
                wait._driver = driver
                continue
            return driver
        except Exception as e:
            print(f"[WARN] Navigation error: {e}")
            if _is_local_driver_hang(e) and attempt <= retries:
                try: driver.quit()
                except Exception: pass
                print("[DEBUG] Rebuilding driver after localhost hang...")
                driver = build_driver_func()
                wait._driver = driver
                continue
            return driver

# =========================
# Seat view terminal-state detection
# =========================
def switch_into_seat_iframe_if_any(driver) -> bool:
    try:
        iframes = driver.find_elements(By.CSS_SELECTOR,
            "#SeatMapLayout iframe, iframe#SeatPickerIFrame, iframe.seatmap-iframe")
        if iframes:
            driver.switch_to.frame(iframes[0]); return True
    except Exception:
        pass
    return False

def close_possible_popups(driver):
    for sel in [
        "#SeatPickerModal__Alert button.js-modal-close",
        "[data-test='modal-close']",
        ".js-modal-close",
        ".modal button[aria-label='Close']",
        "[aria-label='Close']",
        "button[aria-label='Dismiss']",
    ]:
        try:
            driver.execute_script(
                "const el=document.querySelector(arguments[0]); if(el) el.click();", sel
            )
        except Exception:
            pass

def wait_for_seat_view_or_terminal(driver: webdriver.Chrome, timeout=30) -> str:
    """
    Returns: 'seatmap' | 'ga' | 'soldout' | 'unknown'
    """
    low = "abcdefghijklmnopqrstuvwxyz"
    def _has_text(texts: List[str]) -> bool:
        x = " or ".join([f"contains(translate(.,'{low.upper()}','{low}'),'{t.lower()}')" for t in texts])
        sel = f"//*[ {x} ]"
        return len(driver.find_elements(By.XPATH, sel)) > 0

    end = time.time() + timeout
    switched = False
    while time.time() < end:
        try:
            if driver.find_elements(By.CSS_SELECTOR, DOM_READY_SEL) or \
               driver.find_elements(By.CSS_SELECTOR, ".seat-map, canvas.seatmap, [data-testid='seat-map']"):
                return "seatmap"
            if _has_text(["general admission", "no seat selection"]): return "ga"
            if _has_text(["sold out", "no seats available"]): return "soldout"
        except Exception:
            pass
        if not switched and switch_into_seat_iframe_if_any(driver):
            switched = True
        time.sleep(0.25)
    return "unknown"

# =========================
# Prefer seat JSON via performance logs
# =========================
def get_first_json_response(driver: webdriver.Chrome, url_hints: List[str], timeout=JSON_WAIT_SEC) -> Optional[Dict]:
    try: driver.execute_cdp_cmd("Network.enable", {})
    except Exception: pass
    end = time.time() + timeout
    seen = set()
    while time.time() < end:
        try:
            for entry in driver.get_log("performance"):
                try:
                    msg = json.loads(entry["message"])["message"]
                    if msg.get("method") != "Network.responseReceived": continue
                    params = msg.get("params", {})
                    resp = params.get("response", {})
                    req_id = params.get("requestId")
                    url = resp.get("url", ""); mime = resp.get("mimeType", "")
                    if not req_id or req_id in seen: continue
                    if "json" not in (mime or "").lower(): continue
                    if not any(h in url for h in url_hints): continue
                    seen.add(req_id)
                    body = driver.execute_cdp_cmd("Network.getResponseBody", {"requestId": req_id})
                    raw = body.get("body", "")
                    if raw: return json.loads(raw)
                except Exception:
                    pass
        except Exception:
            pass
        time.sleep(0.2)
    return None

def parse_counts_from_json(payload: Dict) -> Optional[Tuple[int,int,int]]:
    """
    Adjust to your payload shape once known.
    Expecting list of seats with type/status fields.
    """
    try:
        seats = payload.get("seats") or payload.get("SeatMap") or payload
        if isinstance(seats, dict) and "seats" in seats: seats = seats["seats"]
        if not isinstance(seats, list): return None
        total = sum(1 for s in seats if str(s.get("type","SEAT")).upper() in ("SEAT","WHEELCHAIR","COMPANION"))
        avail = sum(1 for s in seats if str(s.get("status","")).upper() in ("AVAILABLE","FREE","OPEN"))
        resvd = total - avail
        return (avail, resvd, total) if total > 0 else None
    except Exception:
        return None

# =========================
# DOM fallback with stabilization
# =========================
def stable_read_dom_counts(driver, reads=3, gap=0.25) -> Tuple[int,int,int]:
    last = None; same = 0
    def _read():
        return driver.execute_script("""
            const avail=document.querySelectorAll('div.seat-map__seat.availableSeat, .seat.available, .seats .available').length;
            const resvd=document.querySelectorAll('div.seat-map__seat.reservedSeat, .seat.reserved, .seats .reserved').length;
            return [avail, resvd, avail+resvd];
        """)
    for _ in range(reads):
        try:
            a,r,t = _read(); a,r,t = int(a),int(r),int(t)
        except Exception:
            a=r=t=0
        if (a,r,t) == last:
            same += 1
            if same >= 1: return a,r,t
        else:
            same = 0
        last = (a,r,t); time.sleep(gap)
    return last if last else (0,0,0)

# =========================
# Core scrape loop
# =========================
def fetch_seat_counts_for_urls(df: pd.DataFrame, retries=RETRIES_PER_URL) -> pd.DataFrame:
    for col in ["available seats","reserved seats","total seats","source","final_state","retries_used","driver_recycled"]:
        if col not in df.columns: df[col] = ""

    driver = build_driver()
    wait = WebDriverWait(driver, EXPLICIT_WAIT_SEC)
    visited = 0

    try:
        for idx, row in df.iterrows():
            url = str(row.get("Show URL") or "").strip()
            if not url:
                print(f"[{idx}] Skipping (no URL)."); continue

            theater = row.get("Theater Name","(unknown)")
            showtime = row.get("Showtime","(?)")
            print(f"[{idx}] {theater} | {showtime}")

            if visited and visited % RECYCLE_EVERY_N == 0:
                print(f"[DEBUG] Recycling driver proactively after {visited} URLs")
                try: driver.quit()
                except Exception: pass
                driver = build_driver(); wait = WebDriverWait(driver, EXPLICIT_WAIT_SEC)
                df.at[idx, "driver_recycled"] = "1"

            success = False
            for attempt in range(1, retries+1):
                lo,hi = JITTERS_SEC[min(attempt-1,len(JITTERS_SEC)-1)]
                if hi>0: time.sleep(random.uniform(lo,hi))
                try:
                    driver = navigate_with_recovery(driver, url, wait, build_driver, retries=RETRY_LOCALHOST)
                    try:
                        WebDriverWait(driver, 20).until(
                            lambda d: d.execute_script("return document.readyState") in ("interactive","complete")
                        )
                    except Exception:
                        pass
                    close_possible_popups(driver)

                    state = wait_for_seat_view_or_terminal(driver, timeout=30)
                    if state == "ga":
                        print(f"  Attempt {attempt}: General Admission")
                        df.at[idx,"source"]="ga"; df.at[idx,"final_state"]="ga"; df.at[idx,"retries_used"]=attempt
                        success=True; break
                    if state == "soldout":
                        print(f"  Attempt {attempt}: Sold Out")
                        df.at[idx,"available seats"]="0"; df.at[idx,"total seats"]="0"
                        df.at[idx,"source"]="soldout"; df.at[idx,"final_state"]="soldout"; df.at[idx,"retries_used"]=attempt
                        success=True; break

                    payload = get_first_json_response(driver, JSON_URL_HINTS, timeout=JSON_WAIT_SEC)
                    if payload:
                        counts = parse_counts_from_json(payload)
                        if counts:
                            a,r,t = counts
                            print(f"  Attempt {attempt} [api]: A={a} R={r} T={t}")
                            df.at[idx,"available seats"]=a; df.at[idx,"reserved seats"]=r; df.at[idx,"total seats"]=t
                            df.at[idx,"source"]="api"; df.at[idx,"final_state"]="ok"; df.at[idx,"retries_used"]=attempt
                            success=True; break

                    a,r,t = stable_read_dom_counts(driver, reads=3, gap=0.25)
                    print(f"  Attempt {attempt} [dom]: A={a} R={r} T={t}")
                    if t>0:
                        df.at[idx,"available seats"]=a; df.at[idx,"reserved seats"]=r; df.at[idx,"total seats"]=t
                        df.at[idx,"source"]="dom"; df.at[idx,"final_state"]="ok"; df.at[idx,"retries_used"]=attempt
                        success=True; break

                    print("  ⚠️ Total seats = 0, prepping retry...")
                    try: driver.execute_cdp_cmd("Network.clearBrowserCache", {})
                    except Exception: pass
                    try: driver.execute_script("window.localStorage.clear(); window.sessionStorage.clear();")
                    except Exception: pass
                    try: driver.refresh()
                    except Exception: pass

                except Exception as e:
                    print(f"  Error on attempt {attempt}: {e}")
                    if _is_local_driver_hang(e):
                        try: driver.quit()
                        except Exception: pass
                        driver = build_driver(); wait = WebDriverWait(driver, EXPLICIT_WAIT_SEC)

            if not success:
                print("  ❌ Failed after retries.")
                df.at[idx,"final_state"]="zero_after_retries"; df.at[idx,"retries_used"]=RETRIES_PER_URL
            visited += 1

    finally:
        try: driver.quit()
        except Exception:
            pass

    return df

# =========================
# GCS listing/exists fallback
# =========================
def _ensure_gcs_clients():
    """Build fallback list/exists using google-cloud-storage if your helper lacks them."""
    if list_blobs and blob_exists:
        return None
    try:
        from google.cloud import storage
    except Exception as e:
        print("[ERROR] google-cloud-storage not available and gcs_io has no list/exists.", file=sys.stderr)
        raise
    client = storage.Client()
    return client

def _list_blobs_fallback(client, bucket: str, prefix: str) -> List[str]:
    it = client.list_blobs(bucket, prefix=prefix)
    return [b.name for b in it]

def _blob_exists_fallback(client, bucket: str, name: str) -> bool:
    b = client.bucket(bucket).blob(name)
    return b.exists()

# =========================
# Folder-driven orchestration (single pod, process all)
# =========================
def process_folder(bucket: str, input_prefix: str, output_prefix: str,
                   only_states: Optional[List[str]] = None):
    """
    Iterate gs://bucket/input_prefix/*.csv ; for each input, if
    gs://bucket/output_prefix/<basename>.csv exists -> skip, else process.
    """
    print(f"[INFO] Scanning gs://{bucket}/{input_prefix} for state CSVs...")
    client = _ensure_gcs_clients()

    # List CSVs
    if list_blobs:
        names = [n for n in list_blobs(bucket, input_prefix) if n.lower().endswith(".csv")]
    else:
        names = [n for n in _list_blobs_fallback(client, bucket, input_prefix) if n.lower().endswith(".csv")]

    if only_states:
        only_set = {s.strip().lower() for s in only_states}
        def state_of(name: str) -> str:
            base = os.path.basename(name)
            return os.path.splitext(base)[0]
        names = [n for n in names if state_of(n).lower() in only_set]

    print(f"[INFO] Found {len(names)} input CSVs to consider.")

    processed = skipped = 0
    for inp in sorted(names):
        base = os.path.basename(inp)
        outp = f"{output_prefix}/{base}"
        exists = (blob_exists(bucket, outp) if blob_exists
                  else _blob_exists_fallback(client, bucket, outp))
        if exists:
            print(f"[SKIP] Output exists for {base} -> gs://{bucket}/{outp}")
            skipped += 1
            continue

        print(f"[RUN ] Processing {base}")
        with tempfile.TemporaryDirectory() as td:
            local_in = os.path.join(td, base)
            download_blob_to_file(bucket, inp, local_in)

            df = pd.read_csv(local_in)
            df = df[df["Show URL"].astype(str).str.len() > 0].reset_index(drop=True)
            if len(df) == 0:
                print(f"[WARN] No show URLs in {base}; writing empty output.")
                local_out = os.path.join(td, base)
                df.to_csv(local_out, index=False)
                upload_file(bucket, outp, local_out)
                processed += 1
                continue

            df = fetch_seat_counts_for_urls(df, retries=RETRIES_PER_URL)

            local_out = os.path.join(td, base)
            df.to_csv(local_out, index=False)
            upload_file(bucket, outp, local_out)
            print(f"✅ Uploaded gs://{bucket}/{outp}")
            processed += 1

    print(f"[SUMMARY] processed={processed}, skipped(existing)={skipped}, total_seen={len(names)}")

# =========================
# Indexed orchestration (one file per pod)
# =========================
def process_indexed(bucket: str, input_prefix: str, output_prefix: str, job_index: int):
    """
    Each pod lists files and processes the file at position JOB_INDEX (if present).
    Safe to overprovision completions; extra indices exit early.
    """
    client = _ensure_gcs_clients()
    if list_blobs:
        names = [n for n in list_blobs(bucket, input_prefix) if n.lower().endswith(".csv")]
    else:
        names = [n for n in _list_blobs_fallback(client, bucket, input_prefix) if n.lower().endswith(".csv")]
    names = sorted(names)

    total = len(names)
    print(f"[INFO] Found {total} input CSVs. JOB_INDEX={job_index}")
    if job_index >= total:
        print("[INFO] This index has no file yet; exiting.")
        return

    inp = names[job_index]
    base = os.path.basename(inp)
    outp = f"{output_prefix}/{base}"

    exists = (blob_exists(bucket, outp) if blob_exists
              else _blob_exists_fallback(client, bucket, outp))
    if exists:
        print(f"[SKIP] Output exists for {base} -> gs://{bucket}/{outp}")
        return

    print(f"[RUN ] Processing {base}")
    with tempfile.TemporaryDirectory() as td:
        local_in = os.path.join(td, base)
        download_blob_to_file(bucket, inp, local_in)

        df = pd.read_csv(local_in)
        df = df[df['Show URL'].astype(str).str.len() > 0].reset_index(drop=True)
        if len(df) == 0:
            print(f"[WARN] No show URLs in {base}; writing empty output.")
            local_out = os.path.join(td, base)
            df.to_csv(local_out, index=False)
            upload_file(bucket, outp, local_out)
            print(f"✅ Uploaded gs://{bucket}/{outp}")
            return

        df = fetch_seat_counts_for_urls(df, retries=RETRIES_PER_URL)
        local_out = os.path.join(td, base)
        df.to_csv(local_out, index=False)
        upload_file(bucket, outp, local_out)
        print(f"✅ Uploaded gs://{bucket}/{outp}")

# =========================
# Entrypoint
# =========================
def main():
    bucket        = os.environ["BUCKET"]
    input_prefix  = os.environ.get("INPUT_PREFIX")      # e.g. urls_by_state/2025-09-24
    output_prefix = os.environ.get("OUTPUT_PREFIX")     # e.g. seats/2025-09-24
    job_index_env = os.environ.get("JOB_INDEX")
    only_states   = os.environ.get("ONLY_STATES","").strip()

    if not input_prefix or not output_prefix:
        print("[ERROR] Set INPUT_PREFIX and OUTPUT_PREFIX env vars.", file=sys.stderr)
        sys.exit(1)

    if job_index_env is not None:
        # One file per pod (Indexed Job)
        process_indexed(bucket, input_prefix, output_prefix, int(job_index_env))
    else:
        # Single pod processes all files, skipping those already done
        states_filter = [s for s in only_states.split(",") if s.strip()] if only_states else None
        process_folder(bucket, input_prefix, output_prefix, states_filter)

if __name__ == "__main__":
    main()
