# src/process_seat_count_batch.py
import os, time, tempfile
import pandas as pd
from typing import Tuple
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.service import Service

# use your existing helper (no new deps)
from src.common.gcs_io import download_blob_to_file, upload_file  # adjust names if differ in gcs_io.py

# ----------------------------
# WebDriver (robust headless)
# ----------------------------
def build_driver():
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
    # paths from Dockerfile ENV (fall back to common defaults)
    options.binary_location = os.environ.get("CHROME_BIN", "/usr/bin/chromium")
    service = Service(os.environ.get("CHROMEDRIVER", "/usr/bin/chromedriver"))
    driver = webdriver.Chrome(service=service, options=options)
    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"}
        )
    except Exception:
        pass
    return driver

# ----------------------------
# Helpers: popups, iframe, polling
# ----------------------------
def js_click_if_exists(driver, selector: str):
    try:
        driver.execute_script(
            "const el=document.querySelector(arguments[0]); if(el) el.click();", selector
        )
    except Exception:
        pass

def switch_into_seat_iframe_if_any(driver) -> bool:
    try:
        iframes = driver.find_elements(By.CSS_SELECTOR, "#SeatMapLayout iframe, iframe#SeatPickerIFrame, iframe.seatmap-iframe")
        if iframes:
            driver.switch_to.frame(iframes[0])
            return True
    except Exception:
        pass
    return False

def close_possible_popups(driver):
    for sel in [
        "#SeatPickerModal__Alert button.js-modal-close",
        "[data-test='modal-close']",
        ".js-modal-close",
        ".modal button[aria-label='Close']",
    ]:
        js_click_if_exists(driver, sel)

def poll_seat_counts(driver, timeout_s=25, interval_s=0.5):
    end = time.time() + timeout_s
    switched = False
    while time.time() < end:
        try:
            avail,resvd,total = driver.execute_script("""
                const a=document.querySelectorAll('div.seat-map__seat.availableSeat').length;
                const r=document.querySelectorAll('div.seat-map__seat.reservedSeat').length;
                return [a,r,a+r];
            """)
            if total and total > 0:
                return int(avail), int(resvd), int(total)
        except Exception:
            pass
        if not switched and switch_into_seat_iframe_if_any(driver):
            switched = True
        time.sleep(interval_s)
    # final attempt
    try:
        avail,resvd,total = driver.execute_script("""
            const a=document.querySelectorAll('div.seat-map__seat.availableSeat').length;
            const r=document.querySelectorAll('div.seat-map__seat.reservedSeat').length;
            return [a,r,a+r];
        """)
        return int(avail), int(resvd), int(total)
    except Exception:
        return 0,0,0

# ----------------------------
# Batch slicing
# ----------------------------
def compute_slice_bounds(job_index: int, urls_per_job: int, total: int) -> Tuple[int,int]:
    start = job_index * urls_per_job
    end = min(start + urls_per_job, total)
    return start, end

# ----------------------------
# Core scrape loop (per-slice)
# ----------------------------
def fetch_seat_counts_for_urls(df: pd.DataFrame, retries=3) -> pd.DataFrame:
    for col in ["available seats","reserved seats","total seats"]:
        if col not in df.columns:
            df[col] = ""
    driver = build_driver()
    try:
        for idx, row in df.iterrows():
            url = str(row.get("Show URL") or "").strip()
            if not url:
                print(f"[{idx}] Skipping (no URL)."); continue
            theater = row.get("Theater Name","(unknown)"); showtime = row.get("Showtime","(?)")
            print(f"[{idx}] {theater} | {showtime}")
            success=False
            for attempt in range(1, retries+1):
                try:
                    try: driver.switch_to.default_content()
                    except Exception: pass
                    driver.get(url)

                    # wait for DOM ready, then close popups (JS)
                    WebDriverWait(driver, 20).until(
                        lambda d: d.execute_script("return document.readyState") in ("interactive","complete")
                    )
                    close_possible_popups(driver)

                    # ensure seat container exists (presence only)
                    WebDriverWait(driver, 20).until(
                        EC.presence_of_element_located((By.ID, "SeatMapLayout"))
                    )

                    a,r,t = poll_seat_counts(driver, timeout_s=25)
                    print(f"  Attempt {attempt}: Available={a}, Reserved={r}, Total={t}")
                    if t > 0:
                        df.at[idx,"available seats"]=a
                        df.at[idx,"reserved seats"]=r
                        df.at[idx,"total seats"]=t
                        success=True
                        break
                    else:
                        print("  ⚠️ Total seats = 0, retrying...")
                        time.sleep(5)
                except Exception as e:
                    print(f"  Error on attempt {attempt}: {e}")
                    time.sleep(5)
            if not success:
                print("  ❌ Failed to fetch seats after retries.")
    finally:
        try: driver.quit()
        except Exception: pass
    return df

# ----------------------------
# Entrypoint
# ----------------------------
def main():
    bucket = os.environ["BUCKET"]
    input_blob = os.environ["MERGED_URLS_BLOB"]           # e.g. urls/all_urls.csv
    urls_per_job = int(os.environ.get("URLS_PER_JOB","20"))
    output_prefix = os.environ.get("SEATS_PREFIX","seats")
    job_index = int(os.environ["JOB_INDEX"])

    print(f"BUCKET={bucket}")
    print(f"MERGED_URLS_BLOB={input_blob}")
    print(f"URLS_PER_JOB={urls_per_job}")
    print(f"SEATS_PREFIX={output_prefix}")
    print(f"JOB_INDEX={job_index}")

    with tempfile.TemporaryDirectory() as td:
        local_in = os.path.join(td, "all_urls.csv")
        # your helper downloads to local path
        download_blob_to_file(bucket, input_blob, local_in)

        df = pd.read_csv(local_in)
        df = df[df["Show URL"].astype(str).str.len() > 0].reset_index(drop=True)
        total = len(df)
        print(f"Total URLs in merged file: {total}")

        start,end = compute_slice_bounds(job_index, urls_per_job, total)
        if start >= total:
            print(f"Job index {job_index} has no work (start={start} >= total={total}). Exiting.")
            return
        shard = df.iloc[start:end].copy()
        print(f"Processing slice: start={start}, end={end}, size={len(shard)}")

        shard = fetch_seat_counts_for_urls(shard, retries=3)

        local_out = os.path.join(td, f"seats_part_{job_index:05d}.csv")
        shard.to_csv(local_out, index=False)
        dest_blob = f"{output_prefix}/part_{job_index:05d}.csv"
        upload_file(bucket, local_out, dest_blob)
        print(f"✅ Uploaded shard to gs://{bucket}/{dest_blob}")

if __name__ == "__main__":
    main()
