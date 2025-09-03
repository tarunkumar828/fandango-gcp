# src/merge_state_urls.py
import os
import tempfile
import pandas as pd
from src.common.gcs_io import list_prefix, download_blob_to_file, upload_file

def main():
    bucket = os.environ["BUCKET"]
    urls_prefix = os.environ.get("URLS_PREFIX", "urls_by_state")
    target_date = os.environ["TARGET_DATE"]
    merged_blob = os.environ.get(
        "MERGED_URLS_BLOB",
        f"urls_by_state/{target_date}/all_urls.csv"
    )

    print(f"[INFO] BUCKET={bucket}")
    print(f"[INFO] URLS_PREFIX={urls_prefix}")
    print(f"[INFO] TARGET_DATE={target_date}")
    print(f"[INFO] MERGED_URLS_BLOB={merged_blob}")

    prefix = f"{urls_prefix}/{target_date}/"
    print(f"[INFO] Listing shards under gs://{bucket}/{prefix}")
    blobs = list_prefix(bucket, prefix)
    shards = [b for b in blobs if b.endswith(".csv")]
    shards.sort()
    print(f"[INFO] Found {len(shards)} shards")

    if not shards:
        print("[WARN] No shard CSVs found. Exiting.")
        return

    frames = []
    with tempfile.TemporaryDirectory() as td:
        for i, blob in enumerate(shards, 1):
            local = os.path.join(td, f"part_{i}.csv")
            print(f"   [DOWNLOAD] {blob} -> {local}")
            download_blob_to_file(bucket, blob, local)
            try:
                df = pd.read_csv(local)
                print(f"      rows={len(df)}")
                frames.append(df)
            except Exception as e:
                print(f"      [WARN] Failed to read {blob}: {e}")

        if not frames:
            print("[ERROR] No valid CSVs merged. Exiting.")
            return

        merged = pd.concat(frames, ignore_index=True)

        # --- De-duplication on Show URL ---
        if "Show URL" not in merged.columns:
            print("[ERROR] No 'Show URL' column found in data!")
            return

        before = len(merged)
        merged = merged.drop_duplicates(subset=["Show URL"], keep="first")
        after = len(merged)
        print(f"[INFO] De-duplicated: {before} -> {after} rows (removed {before - after})")

        # Write back
        local_out = os.path.join(td, "all_urls.csv")
        merged.to_csv(local_out, index=False)
        upload_file(bucket, merged_blob, local_out)
        print(f"✅ Uploaded merged CSV → gs://{bucket}/{merged_blob} (rows={len(merged)})")

if __name__ == "__main__":
    main()