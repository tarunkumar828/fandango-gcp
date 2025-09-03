import os
import csv
import time
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.service import Service

INPUT_DIR = "/app/outputs/urls"
OUTPUT_DIR = "/app/outputs/seat_count"
os.makedirs(OUTPUT_DIR, exist_ok=True)


def build_driver():
    options = webdriver.ChromeOptions()
    # Headless: use the "new" headless, and force desktop layout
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

    # Point to Chromium binary installed in the image
    options.binary_location = os.environ.get("CHROME_BIN", "/usr/bin/chromium")

    # Point to Chromedriver installed in the image
    service = Service(os.environ.get("CHROMEDRIVER", "/usr/bin/chromedriver"))
    driver = webdriver.Chrome(service=service, options=options)
    # Reduce obvious automation fingerprint
    try:
        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
            "source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        })
    except Exception:
        pass
    return driver


def js_click_if_exists(driver, selector):
    try:
        driver.execute_script("""
            const el = document.querySelector(arguments[0]);
            if (el) el.click();
        """, selector)
    except Exception:
        pass


def switch_into_seat_iframe_if_any(driver):
    """Try to switch into an iframe that might contain the seat map."""
    try:
        iframes = driver.find_elements(By.CSS_SELECTOR, "#SeatMapLayout iframe, iframe#SeatPickerIFrame, iframe.seatmap-iframe")
        if iframes:
            driver.switch_to.frame(iframes[0])
            return True
    except Exception:
        pass
    return False


def poll_seat_counts(driver, timeout_s=25, interval_s=0.5):
    """
    Poll with JS to count seats (works even when Selenium 'visibility' fails in headless).
    Returns (available, reserved, total).
    """
    end = time.time() + timeout_s
    switched = False

    while time.time() < end:
        # Try in current context
        try:
            counts = driver.execute_script("""
                const avail = document.querySelectorAll('div.seat-map__seat.availableSeat').length;
                const resvd = document.querySelectorAll('div.seat-map__seat.reservedSeat').length;
                return [avail, resvd, avail + resvd];
            """)
            if counts and counts[2] > 0:
                return tuple(int(x) for x in counts)
        except Exception:
            pass

        # If not found yet, attempt to switch into iframe once
        if not switched:
            if switch_into_seat_iframe_if_any(driver):
                switched = True
                # next loop iteration will run JS inside iframe

        time.sleep(interval_s)

    # Final attempt in whatever context we're in
    try:
        counts = driver.execute_script("""
            const avail = document.querySelectorAll('div.seat-map__seat.availableSeat').length;
            const resvd = document.querySelectorAll('div.seat-map__seat.reservedSeat').length;
            return [avail, resvd, avail + resvd];
        """)
        return tuple(int(x) for x in counts)
    except Exception:
        return (0, 0, 0)


def close_possible_popups(driver):
    """
    Close seat picker modals/popups via JS (works even if Selenium thinks not 'visible').
    Tries a few common selectors.
    """
    selectors = [
        "#SeatPickerModal__Alert button.js-modal-close",
        "[data-test='modal-close']",
        ".js-modal-close",
        ".modal button[aria-label='Close']",
    ]
    for sel in selectors:
        js_click_if_exists(driver, sel)


def process_file(input_csv):
    city = os.path.basename(input_csv).replace("fandango_showtimes_", "").replace(".csv", "")
    output_csv = os.path.join(OUTPUT_DIR, f"fandango_showtimes_{city}_with_seats.csv")

    print(f"\n=== Processing city: {city} ===")
    print(f"Input:  {input_csv}")
    print(f"Output: {output_csv}")

    driver = build_driver()

    rows = []
    with open(input_csv, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)

    # Add seat columns
    for row in rows:
        row["available seats"] = ""
        row["reserved seats"] = ""
        row["total seats"] = ""

    for idx, row in enumerate(rows, 1):
        url = row.get("URL", "")
        if not url:
            print(f"[{idx}] Skipping (no URL).")
            continue

        theater = row.get("Theater Name", "(unknown theater)")
        showtime = row.get("Showtime", "(unknown time)")
        print(f"[{idx}] {theater} | {showtime}")

        success = False
        for attempt in range(1, 4):  # retry up to 3 times
            try:
                # Always reset to top-level before a new load
                try:
                    driver.switch_to.default_content()
                except Exception:
                    pass

                driver.get(url)

                # Wait for DOM to be at least interactive
                WebDriverWait(driver, 20).until(
                    lambda d: d.execute_script("return document.readyState") in ("interactive", "complete")
                )

                # Try closing any popup by JS (headless-safe)
                close_possible_popups(driver)

                # Ensure seat map container exists (presence, not visibility)
                WebDriverWait(driver, 20).until(
                    EC.presence_of_element_located((By.ID, "SeatMapLayout"))
                )

                # Poll for counts via JS (auto-switches into iframe if needed)
                available_count, reserved_count, total_count = poll_seat_counts(driver, timeout_s=25)

                print(f"  Attempt {attempt}: Available={available_count}, Reserved={reserved_count}, Total={total_count}")

                if total_count > 0:
                    row["available seats"] = available_count
                    row["reserved seats"] = reserved_count
                    row["total seats"] = total_count
                    success = True
                    break
                else:
                    print("  ⚠️ Total seats = 0, retrying...")
                    time.sleep(5)
                    # Come back to the top-level before next try
                    try:
                        driver.switch_to.default_content()
                    except Exception:
                        pass

            except Exception as e:
                print(f"  Error on attempt {attempt}: {e}")
                time.sleep(5)
                try:
                    driver.switch_to.default_content()
                except Exception:
                    pass

        if not success:
            print("  ❌ Failed to fetch seats after 3 attempts.")

    # Save results
    if rows:
        with open(output_csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)

    try:
        driver.quit()
    except Exception:
        pass

    print(f"=== Done for {city}! Saved to {output_csv} ===")


if __name__ == "__main__":
    # Process all city files in INPUT_DIR
    for file in os.listdir(INPUT_DIR):
        if file.startswith("fandango_showtimes_") and file.endswith(".csv") and "_with_seats" not in file:
            process_file(os.path.join(INPUT_DIR, file))
