import os
import csv
from io import StringIO
from src.common.gcs_io import list_prefix, read_text, write_text

def main():
    bucket = os.environ["BUCKET"]
    seats_prefix = os.environ.get("SEATS_PREFIX", "seat_count")
    merged_blob = os.environ.get("MERGED_SEATS_BLOB", f"{seats_prefix}/all_seat_counts.csv")

    blobs = [b for b in list_prefix(bucket, f"{seats_prefix}/") if b.endswith(".csv") and b.startswith(f"{seats_prefix}/shard_")]

    out = StringIO()
    w = csv.writer(out)
    w.writerow(["city","url","available_seats"])

    for blob in blobs:
        text = read_text(bucket, blob)
        for i, row in enumerate(csv.reader(text.splitlines())):
            if i == 0:  # skip header
                continue
            if row:
                w.writerow(row[:3])

    write_text(bucket, merged_blob, out.getvalue(), content_type="text/csv")
    print(f"Merged {len(blobs)} shards into gs://{bucket}/{merged_blob}")

if __name__ == "__main__":
    main()
